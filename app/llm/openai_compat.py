"""Any model behind an OpenAI-compatible Chat Completions API: OpenAI, Google Gemini, Azure OpenAI,
Groq, Mistral, OpenRouter, DeepSeek, or a local server such as Ollama or vLLM.

The agent loop keeps history in Claude's message format (text / tool_use / tool_result blocks).
This adapter translates that history and the tool list into Chat Completions requests, and the reply
back into blocks the loop understands, so the rest of the app doesn't change with the provider.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any, Callable

import httpx

from app.llm.gateway import MissingKeyError


class ProviderError(RuntimeError):
    """The provider answered with an error the person can act on."""


class Block(dict):
    """A content block that reads like an SDK object (`b.type`) and serialises like a dict,
    so history stays valid if an HR admin later switches back to Claude."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _get(block: Any, key: str, default: Any = None) -> Any:
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
            for t in tools]


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        role, content = m["role"], m["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":
            texts, calls = [], []
            for b in content:
                kind = _get(b, "type")
                if kind == "text" and _get(b, "text"):
                    texts.append(_get(b, "text"))
                elif kind == "tool_use":
                    calls.append({"id": _get(b, "id"), "type": "function",
                                  "function": {"name": _get(b, "name"), "arguments": json.dumps(_get(b, "input") or {})}})
                # Claude-only blocks (thinking, fallback markers) have no equivalent and are left out.
            msg: dict[str, Any] = {"role": "assistant", "content": "\n".join(texts) or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        texts = []
        for b in content:
            kind = _get(b, "type")
            if kind == "tool_result":
                body = _get(b, "content")
                if not isinstance(body, str):
                    body = json.dumps(body, default=str)
                out.append({"role": "tool", "tool_call_id": _get(b, "tool_use_id"),
                            "content": ("Error: " + body) if _get(b, "is_error") else body})
            elif kind == "text":
                texts.append(_get(b, "text"))
        if texts:
            out.append({"role": "user", "content": "\n".join(texts)})
    return out


STOP = {"tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens", "content_filter": "refusal"}


def from_openai_response(data: dict, model: str, price: tuple[float, float] | None = None) -> SimpleNamespace:
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("The model sent back an empty answer. Try again, or check the model name.")
    choice = choices[0]
    msg = choice.get("message") or {}
    blocks: list[Block] = []
    if msg.get("content"):
        blocks.append(Block(type="text", text=msg["content"]))
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            args = {"_unparsed_arguments": raw[:2000]}  # the tool's validation explains the problem to the model
        blocks.append(Block(type="tool_use", id=tc.get("id") or f"call_{uuid.uuid4().hex[:12]}", name=fn.get("name", ""),
                            input=args if isinstance(args, dict) else {"value": args}))
    finish = choice.get("finish_reason") or "stop"
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) and finish != "length" else STOP.get(finish, "end_turn")
    u = data.get("usage") or {}
    cached = ((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0
    usage = SimpleNamespace(input_tokens=max((u.get("prompt_tokens") or 0) - cached, 0), output_tokens=u.get("completion_tokens") or 0,
                            cache_read_input_tokens=cached, cache_creation_input_tokens=0) if u else None
    return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage, model=data.get("model") or model, price_per_mtok=price)


class OpenAICompatProvider:
    def __init__(self, base_url: str, model: str, key_source: Callable[[], str | None], key_required: bool = True,
                 price: tuple[float, float] | None = None, label: str = "the provider", http: httpx.AsyncClient | None = None) -> None:
        self.base_url, self.model, self.key_source, self.key_required = base_url.rstrip("/"), model, key_source, key_required
        self.price, self.label = price, label
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(300, connect=15))

    def _headers(self) -> dict[str, str]:
        key = self.key_source()
        if not key and self.key_required:
            raise MissingKeyError(f"The agents need an API key for {self.label}. An HR admin adds it in Settings → AI model.")
        return {"Authorization": f"Bearer {key}"} if key else {}

    def ready(self) -> bool:
        return bool(self.model and self.base_url and (self.key_source() or not self.key_required))

    def _error(self, r: httpx.Response) -> ProviderError:
        try:
            detail = (r.json().get("error") or {})
            detail = detail.get("message") if isinstance(detail, dict) else str(detail)
        except ValueError:
            detail = None
        if r.status_code in (401, 403):
            return ProviderError(f"{self.label} rejected the API key. Check it in Settings → AI model.")
        if r.status_code == 404:
            return ProviderError(f"{self.label} doesn't know the model {self.model}, or the API address is wrong.")
        if r.status_code == 429:
            return ProviderError(f"{self.label} is rate-limiting this key or it's out of credit. Try again later.")
        return ProviderError(f"{self.label} answered with an error ({r.status_code}){': ' + detail[:200] if detail else ''}.")

    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        if not self.model:
            raise MissingKeyError(f"Choose a model for {self.label} in Settings → AI model.")
        body: dict[str, Any] = {"model": self.model, "messages": to_openai_messages(system, messages)}
        if tools:
            body["tools"] = to_openai_tools(tools)
        try:
            r = await self.http.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"Couldn't reach {self.label} at {self.base_url} ({type(e).__name__}).") from e
        if r.status_code >= 400:
            raise self._error(r)
        return from_openai_response(r.json(), self.model, self.price)

    async def check(self) -> dict[str, Any]:
        """List the provider's models: checks the key and the model name without spending tokens."""
        try:
            r = await self.http.get(f"{self.base_url}/models", headers=self._headers())
        except MissingKeyError as e:
            return {"ok": False, "message": str(e)}
        except httpx.HTTPError as e:
            return {"ok": False, "message": f"Couldn't reach {self.label} at {self.base_url} ({type(e).__name__})."}
        if r.status_code >= 400:
            return {"ok": False, "message": str(self._error(r))}
        try:
            ids = {m.get("id", "").removeprefix("models/") for m in (r.json().get("data") or [])}
        except (ValueError, AttributeError):
            ids = set()
        if not self.model:
            return {"ok": False, "message": f"Connected to {self.label}. Now enter the model to use."}
        if ids and self.model not in ids:
            return {"ok": False, "message": f"Connected to {self.label}, but {self.model} isn't in its model list. Check the name."}
        return {"ok": True, "message": f"Connected. The agents can use {self.model} on {self.label}."}
