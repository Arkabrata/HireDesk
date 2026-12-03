"""Which model the agents use, chosen by an HR admin in Settings → AI model.

Each provider keeps its own API key in the server's secret store (never in the repository, a
response or the audit log). With no key saved, the provider's usual environment variable is used.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from app.integrations.store import SecretStore

CONFIG = "llm.config"


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    kind: str                  # anthropic | openai (Chat Completions compatible)
    secret: str                # secret-store entry for its key
    env: str | None            # environment variable used when no key is saved
    base_url: str | None       # fixed API address; None = the admin enters it
    key_required: bool
    key_help: str
    models: tuple[str, ...] = ()  # suggestions only; any model id the provider offers works


PROVIDERS: dict[str, ProviderSpec] = {p.id: p for p in (
    ProviderSpec("claude", "Anthropic Claude", "anthropic", "llm.anthropic", "ANTHROPIC_API_KEY", None, True,
                 "Anthropic Console → Settings → API keys", ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")),
    ProviderSpec("openai", "OpenAI", "openai", "llm.openai", "OPENAI_API_KEY", "https://api.openai.com/v1", True,
                 "platform.openai.com → API keys"),
    ProviderSpec("gemini", "Google Gemini", "openai", "llm.gemini", "GEMINI_API_KEY",
                 "https://generativelanguage.googleapis.com/v1beta/openai", True, "Google AI Studio → Get API key"),
    ProviderSpec("openai_compatible", "Other OpenAI-compatible API", "openai", "llm.openai_compatible", None, None, False,
                 "Azure OpenAI, Groq, Mistral, OpenRouter, DeepSeek, or a local server such as Ollama (http://localhost:11434/v1)"),
)}

LOCAL = {"localhost", "127.0.0.1", "::1"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LLMSettings:
    def __init__(self, store: SecretStore, default_model: str = "claude-opus-5-5") -> None:
        self.store, self.default_model = store, default_model

    # ---- active provider and model ----
    def config(self) -> dict[str, Any]:
        c = dict(self.store.get(CONFIG) or {})
        c.setdefault("provider", "claude")
        if c["provider"] not in PROVIDERS:
            c["provider"] = "claude"
        if not c.get("model") and c["provider"] == "claude":
            c["model"] = self.default_model
        return c

    def spec(self, provider: str | None = None) -> ProviderSpec:
        return PROVIDERS[provider or self.config()["provider"]]

    def base_url(self, provider: str | None = None) -> str | None:
        s = self.spec(provider)
        return s.base_url or (self.config().get("base_url") if s.id == self.config()["provider"] else None)

    def price(self) -> tuple[float, float] | None:
        c = self.config()
        return (float(c["price_in"]), float(c["price_out"])) if c.get("price_in") is not None and c.get("price_out") is not None else None

    # ---- keys ----
    def saved_key(self, provider: str | None = None) -> str | None:
        return (self.store.get(self.spec(provider).secret) or {}).get("api_key") or None

    def key(self, provider: str | None = None) -> str | None:
        s = self.spec(provider)
        return self.saved_key(s.id) or (os.getenv(s.env) if s.env else None) or None

    def source(self, provider: str | None = None) -> str | None:
        s = self.spec(provider)
        if self.saved_key(s.id):
            return "settings"
        if s.env and os.getenv(s.env):
            return "environment"
        return None

    def view(self) -> dict[str, Any]:
        c, s = self.config(), self.spec()
        k = self.store.get(s.secret) or {}
        return {"provider": s.id, "provider_name": s.name, "model": c.get("model") or "", "base_url": self.base_url() or "",
                "price_in": c.get("price_in"), "price_out": c.get("price_out"),
                "saved": bool(k.get("api_key")), "saved_by": k.get("saved_by"), "saved_at": k.get("saved_at"), "source": self.source(),
                "providers": [{"id": p.id, "name": p.name, "kind": p.kind, "fixed_url": p.base_url, "key_required": p.key_required,
                               "key_help": p.key_help, "env": p.env, "models": list(p.models), "key_saved": bool(self.saved_key(p.id))}
                              for p in PROVIDERS.values()]}

    # ---- changes ----
    def save(self, api_key: str | None, by: str) -> dict[str, Any]:
        """Save a key for the active provider (kept for callers that only send a key)."""
        return self.update({"api_key": api_key}, by)

    def update(self, body: dict[str, Any], by: str) -> dict[str, Any]:
        c = self.config()
        provider = body.get("provider") or c["provider"]
        if provider not in PROVIDERS:
            raise ValueError("Pick a provider from the list.")
        s = PROVIDERS[provider]
        switching = provider != c["provider"]
        model = str(body["model"]).strip() if body.get("model") is not None else ("" if switching else c.get("model", ""))
        if provider == "claude" and not model:
            model = self.default_model
        if model and (len(model) > 200 or re.search(r"\s", model)):
            raise ValueError("Enter the model id exactly as the provider lists it, with no spaces.")
        base = s.base_url
        if not base and s.kind != "anthropic":
            base = str(body.get("base_url") or ("" if switching else c.get("base_url") or "")).strip().rstrip("/")
            u = urlparse(base)
            if not base or u.scheme not in ("https", "http") or not u.netloc or (u.scheme == "http" and u.hostname not in LOCAL):
                raise ValueError("Enter the API address, starting with https:// (http:// only for a server on this computer).")
        price_in, price_out = (body.get("price_in"), body.get("price_out")) if "price_in" in body or "price_out" in body else \
            ((None, None) if switching else (c.get("price_in"), c.get("price_out")))
        for v in (price_in, price_out):
            if v is not None and (not isinstance(v, (int, float)) or v < 0 or v > 1000):
                raise ValueError("Prices are US dollars per million tokens, between 0 and 1000.")
        key = (body.get("api_key") or "").strip()
        if key:
            if re.search(r"\s", key) or not 8 <= len(key) <= 400:
                raise ValueError("That doesn't look like an API key. Copy it again from the provider.")
            self.store.put(s.secret, {"api_key": key, "saved_by": by, "saved_at": _now()})
        self.store.put(CONFIG, {"provider": provider, "model": model, "base_url": base if not s.base_url and s.kind != "anthropic" else None,
                                "price_in": price_in, "price_out": price_out, "saved_by": by, "saved_at": _now()})
        return self.view()

    def delete_key(self, provider: str | None = None) -> dict[str, Any]:
        self.store.delete(self.spec(provider).secret)
        return self.view()

    def delete(self) -> dict[str, Any]:
        return self.delete_key()


LLMKeySettings = LLMSettings  # older name
