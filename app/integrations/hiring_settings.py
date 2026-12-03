"""Connector settings where exactly one connector of a kind is active: the hiring system (Keka, greytHR, ...),
the email mailbox and the calendar. Managed by HR admins from the console; secret fields are write-only.

Keys saved by the old Keka-only settings are moved over on first load.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from app.hiring.base import ConnectorSpec
from app.hiring.registry import CONNECTORS
from app.integrations.common import mask, safe_error
from app.integrations.store import SecretStore

class ConnectorSettings:
    def __init__(self, store: SecretStore, on_change: Callable[[Any, ConnectorSpec | None], None], *,
                 registry: dict[str, ConnectorSpec], prefix: str,
                 http_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        self.store, self.on_change, self.http_factory = store, on_change, http_factory
        self.registry, self.prefix = registry, prefix
        self.ACTIVE = f"{prefix}:active"
        self._instances: dict[str, Any] = {}  # practice connectors keep their data while the server runs

    def _key(self, cid: str) -> str:
        return f"{self.prefix}:{cid}"

    def _migrate_legacy_keka(self) -> None:  # used by HiringSettings
        old = self.store.get("keka")
        if old and not self.store.get(self._key("keka")):
            values = {k: old.get(k, "") for k in ("env", "tenant", "client_id", "client_secret", "api_key")}
            self.store.put(self._key("keka"), {"values": values, "updated_by": old.get("updated_by"), "updated_at": old.get("updated_at"),
                                          "last_test": old.get("last_test")})
            if not self.store.get(self.ACTIVE):
                self.store.put(self.ACTIVE, {"id": "keka"})
            self.store.delete("keka")

    # ---- reading ----
    def spec(self, cid: str) -> ConnectorSpec:
        if cid not in self.registry:
            raise KeyError(cid)
        return self.registry[cid]

    def saved(self, cid: str) -> dict[str, Any] | None:
        return self.store.get(self._key(cid))

    def active_id(self) -> str | None:
        a = self.store.get(self.ACTIVE)
        return a["id"] if a else None

    def build(self, cid: str) -> Any:
        spec = self.spec(cid)
        if cid == "practice":
            self._instances.setdefault("practice", spec.factory({}, None))
            return self._instances["practice"]
        s = self.saved(cid)
        if not s:
            raise ValueError(f"{spec.name} isn't set up yet. Save its settings first.")
        http = self.http_factory() if self.http_factory else None
        return spec.factory(s["values"], http)

    def active_connector(self) -> tuple[Any, ConnectorSpec] | None:
        cid = self.active_id()
        if not cid or cid not in self.registry:
            return None
        try:
            return self.build(cid), self.registry[cid]
        except Exception:
            return None

    def view(self) -> list[dict[str, Any]]:
        active = self.active_id()
        out = []
        for cid, spec in self.registry.items():
            s = self.saved(cid)
            values = {}
            if s:
                for f in spec.fields:
                    v = s["values"].get(f.name, "")
                    values[f.name] = (mask(v) if v else None) if f.kind == "secret" else v
            out.append({**spec.public(), "configured": cid == "practice" or bool(s), "active": cid == active, "values": values,
                        "updated_by": (s or {}).get("updated_by"), "updated_at": (s or {}).get("updated_at"),
                        "last_test": (s or {}).get("last_test")})
        return out

    # ---- changing ----
    def save(self, cid: str, values: dict[str, Any], by: str) -> dict[str, Any]:
        spec = self.spec(cid)
        if cid == "practice":
            raise ValueError("The practice system has no settings.")
        old = (self.saved(cid) or {}).get("values", {})
        clean: dict[str, str] = {}
        for f in spec.fields:
            v = str(values.get(f.name) or "").strip()
            if not v and (f.kind == "secret" or old.get(f.name)):
                v = old.get(f.name, "")  # blank keeps the saved value
            if not v and f.default:
                v = f.default
            if f.kind == "select" and v and v not in {o for o, _ in f.options}:
                raise ValueError(f"{f.label}: choose one of {', '.join(l for _, l in f.options)}")
            if f.kind == "url" and v and not v.startswith("https://"):
                raise ValueError(f"{f.label}: use an https:// address")
            clean[f.name] = v
        if spec.normalize:
            clean = spec.normalize(clean)
        missing = [f.label for f in spec.fields if f.required and not clean.get(f.name)]
        if missing:
            raise ValueError("Missing: " + ", ".join(missing))
        self.store.put(self._key(cid), {"values": clean, "updated_by": by, "updated_at": datetime.now(timezone.utc).isoformat(), "last_test": None})
        self._instances.pop(cid, None)
        if self.active_id() == cid:
            self._notify()
        return next(v for v in self.view() if v["id"] == cid)

    async def test(self, cid: str) -> dict[str, Any]:
        spec = self.spec(cid)
        connector = self.build(cid)
        at = datetime.now(timezone.utc).isoformat()
        try:
            info = await connector.test_connection()
            result = {"ok": True, "at": at, "message": info.get("message", "Connected.")}
        except Exception as e:  # report every failure the same safe way
            result = {"ok": False, "at": at, "message": safe_error(e, spec.name)}
        s = self.saved(cid)
        if s:
            s["last_test"] = result
            self.store.put(self._key(cid), s)
        return result

    def activate(self, cid: str) -> None:
        spec = self.spec(cid)
        if cid != "practice" and not self.saved(cid):
            raise ValueError(f"Set up {spec.name} before making it the active hiring system.")
        self.store.put(self.ACTIVE, {"id": cid})
        self._notify()

    def disconnect(self, cid: str) -> None:
        self.spec(cid)
        self.store.delete(self._key(cid))
        self._instances.pop(cid, None)
        if self.active_id() == cid:
            self.store.delete(self.ACTIVE)
            self._notify()

    def _notify(self) -> None:
        got = self.active_connector()
        self.on_change(*(got if got else (None, None)))


class HiringSettings(ConnectorSettings):
    def __init__(self, store: SecretStore, on_change: Callable[[Any, ConnectorSpec | None], None],
                 http_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        super().__init__(store, on_change, registry=CONNECTORS, prefix="hiring", http_factory=http_factory)
        self._migrate_legacy_keka()
