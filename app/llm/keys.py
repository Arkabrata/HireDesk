"""The Claude API key, entered by an HR admin in Settings → AI model.

The key lives in the server's secret store (never in the repository, never in a response or the
audit log). If none is saved there, ANTHROPIC_API_KEY from the environment is used instead.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any

from app.integrations.store import SecretStore

SECRET_NAME = "llm.anthropic"


class LLMKeySettings:
    def __init__(self, store: SecretStore) -> None:
        self.store = store

    def saved_key(self) -> str | None:
        v = self.store.get(SECRET_NAME)
        return (v or {}).get("api_key") or None

    def key(self) -> str | None:
        """The key the agents use: the one saved in Settings, else ANTHROPIC_API_KEY."""
        return self.saved_key() or os.getenv("ANTHROPIC_API_KEY") or None

    def source(self) -> str | None:
        if self.saved_key():
            return "settings"
        if os.getenv("ANTHROPIC_API_KEY"):
            return "environment"
        return None

    def view(self) -> dict[str, Any]:
        v = self.store.get(SECRET_NAME) or {}
        return {"saved": bool(v.get("api_key")), "saved_by": v.get("saved_by"), "saved_at": v.get("saved_at"), "source": self.source()}

    def save(self, api_key: str, by: str) -> dict[str, Any]:
        key = (api_key or "").strip()
        if not key:
            raise ValueError("Paste the API key first.")
        if re.search(r"\s", key) or not 20 <= len(key) <= 400:
            raise ValueError("That doesn't look like an API key. Copy it again from the Anthropic Console (API keys).")
        self.store.put(SECRET_NAME, {"api_key": key, "saved_by": by, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        return self.view()

    def delete(self) -> dict[str, Any]:
        self.store.delete(SECRET_NAME)
        return self.view()
