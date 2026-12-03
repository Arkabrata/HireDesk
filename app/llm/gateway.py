"""LLM gateway. The agent loop talks to an LLMProvider, never to a vendor SDK directly.

ClaudeProvider is the production provider. Another vendor can be added later as a
second class with the same `complete` signature, returning an object with
`.content` (blocks with `.type`) and `.stop_reason`.
"""

from __future__ import annotations

from typing import Any, Callable, Protocol

import anthropic

NO_KEY = "The agents need a Claude API key. An HR admin adds it in Settings → AI model."


class MissingKeyError(RuntimeError):
    """No API key is set, so the model can't be called."""


class LLMProvider(Protocol):
    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        """Run one model turn and return the response message."""


class ClaudeProvider:
    def __init__(
        self,
        model: str = "claude-opus-5-5",
        effort: str = "medium",
        client: anthropic.AsyncAnthropic | None = None,
        key_source: Callable[[], str | None] | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        # The key is never in the code: it comes from Settings → AI model (key_source), else
        # ANTHROPIC_API_KEY, else the SDK's own sign-in (`ant auth login`).
        self._fixed = client
        self._key_source = key_source or (lambda: None)
        self._client: anthropic.AsyncAnthropic | None = None
        self._client_key: str | None = None

    @property
    def client(self) -> anthropic.AsyncAnthropic:
        if self._fixed is not None:
            return self._fixed
        key = self._key_source()
        if self._client is None or key != self._client_key:
            try:
                c = anthropic.AsyncAnthropic(api_key=key) if key else anthropic.AsyncAnthropic()
            except anthropic.AnthropicError as e:
                raise MissingKeyError(NO_KEY) from e
            if not any(getattr(c, a, None) for a in ("api_key", "auth_token", "credentials", "_custom_auth")):
                raise MissingKeyError(NO_KEY)  # no key anywhere
            self._client, self._client_key = c, key
        return self._client

    def ready(self) -> bool:
        try:
            self.client
        except MissingKeyError:
            return False
        return True

    async def check(self) -> dict[str, Any]:
        """Check the key without spending tokens: look up the model."""
        try:
            m = await self.client.models.retrieve(self.model)
        except MissingKeyError as e:
            return {"ok": False, "message": str(e)}
        except anthropic.AuthenticationError:
            return {"ok": False, "message": "Anthropic rejected this key. Check it in the Anthropic Console, or paste a new one."}
        except anthropic.PermissionDeniedError:
            return {"ok": False, "message": f"This key can't use {self.model}. Check the key's workspace in the Anthropic Console."}
        except anthropic.NotFoundError:
            return {"ok": False, "message": f"The key works, but the model {self.model} wasn't found. Check CLAUDE_MODEL."}
        except anthropic.APIConnectionError:
            return {"ok": False, "message": "Couldn't reach Anthropic from this server. Check its internet connection."}
        except anthropic.APIStatusError as e:
            return {"ok": False, "message": f"Anthropic answered with an error ({e.status_code}). Try again in a minute."}
        return {"ok": True, "message": f"Connected. The agents can use {getattr(m, 'display_name', None) or self.model}."}

    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        # Thinking is always on for Claude Opus 5.5; effort controls depth (default is medium).
        # cache_control caches the stable prefix (tools + system prompt) across turns.
        # Server-side fallbacks re-run a declined request on a fallback model in the same call.
        return await self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            tools=tools,
            messages=messages,
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
