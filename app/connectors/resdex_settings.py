"""Naukri Resdex access, entered by an HR admin in Settings → Naukri Resdex.

The API key is kept in the server's secret store and never returned. The base URL comes from Naukri
with the partner contract, so it is shown back to help HR check it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from app.connectors.resdex import ResdexConnector
from app.integrations.store import SecretStore

SECRET_NAME = "sourcing.resdex"


class ResdexSettings:
    def __init__(self, store: SecretStore, on_change: Callable[[ResdexConnector | None], None]) -> None:
        self.store, self.on_change = store, on_change

    def saved(self) -> dict[str, Any] | None:
        v = self.store.get(SECRET_NAME)
        return v if v and v.get("api_key") and v.get("base_url") else None

    def connector(self) -> ResdexConnector | None:
        v = self.saved()
        return ResdexConnector(v["api_key"], v["base_url"]) if v else None

    def view(self) -> dict[str, Any]:
        v = self.saved() or {}
        return {"saved": bool(v), "base_url": v.get("base_url"), "saved_by": v.get("saved_by"), "saved_at": v.get("saved_at")}

    def save(self, body: dict[str, Any], by: str) -> dict[str, Any]:
        old = self.saved() or {}
        key = str(body.get("api_key") or "").strip() or old.get("api_key")  # blank keeps the saved key
        url = str(body.get("base_url") or "").strip().rstrip("/")
        if not key:
            raise ValueError("Paste the Resdex API key Naukri gave you.")
        if any(c.isspace() for c in key) or len(key) > 400:
            raise ValueError("That doesn't look like an API key. Copy it again from Naukri's partner email or portal.")
        if not url.startswith("https://") or " " in url or len(url) > 300:
            raise ValueError("Enter the API address Naukri gave you, starting with https://")
        self.store.put(SECRET_NAME, {"api_key": key, "base_url": url, "saved_by": by,
                                     "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        self.on_change(self.connector())
        return self.view()

    def delete(self) -> dict[str, Any]:
        self.store.delete(SECRET_NAME)
        self.on_change(None)
        return self.view()
