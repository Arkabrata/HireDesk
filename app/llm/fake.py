"""Providers that make no model calls: a scripted one for tests and an offline one for UI work."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any


def text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def tool_use(id: str, name: str, input: dict) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id, name=name, input=input)


def message(*blocks: SimpleNamespace, stop_reason: str | None = None) -> SimpleNamespace:
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


class ScriptedProvider:
    """Returns pre-built responses in order and records every request it received."""

    def __init__(self, responses: list[SimpleNamespace]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        self.requests.append({"system": system, "tools": tools, "messages": [dict(m) for m in messages]})
        if not self.responses:
            raise RuntimeError("ScriptedProvider ran out of responses")
        return self.responses.pop(0)


class OfflineProvider:
    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        return message(text("The model is switched off (LLM_PROVIDER=offline). Tools and approvals still work over the API."))
