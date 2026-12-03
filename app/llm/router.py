"""Sends each model call to the provider an HR admin picked in Settings → AI model.
A change there takes effect on the next call; no restart."""

from __future__ import annotations

from typing import Any, Callable

from app.llm.keys import LLMSettings


class LLMRouter:
    def __init__(self, llm: LLMSettings, claude_factory: Callable[..., Any], openai_factory: Callable[..., Any], effort: str = "medium") -> None:
        self.llm, self.claude_factory, self.openai_factory, self.effort = llm, claude_factory, openai_factory, effort
        self._cache: tuple[tuple, Any] | None = None

    def _active(self) -> Any:
        c, s = self.llm.config(), self.llm.spec()
        sig = (s.id, c.get("model"), self.llm.base_url(), self.llm.price())
        if self._cache is None or self._cache[0] != sig:
            if s.kind == "anthropic":
                p = self.claude_factory(c.get("model") or self.llm.default_model, self.effort, key_source=lambda: self.llm.key("claude"))
            else:
                pid = s.id
                p = self.openai_factory(self.llm.base_url() or "", c.get("model") or "", key_source=lambda: self.llm.key(pid),
                                        key_required=s.key_required, price=self.llm.price(), label=s.name)
            self._cache = (sig, p)
        return self._cache[1]

    @property
    def model(self) -> str:
        return getattr(self._active(), "model", "") or ""

    @property
    def provider_id(self) -> str:
        return self.llm.spec().id

    @property
    def client(self) -> Any:
        """Claude's SDK client, for the JD importer's structured output; None with other providers."""
        return self._active().client if self.provider_id == "claude" else None

    def ready(self) -> bool:
        a = self._active()
        return a.ready() if hasattr(a, "ready") else True

    async def check(self) -> dict[str, Any]:
        return await self._active().check()

    async def complete(self, **kw: Any) -> Any:
        return await self._active().complete(**kw)
