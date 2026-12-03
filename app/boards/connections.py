"""Which job-board plugins are connected, their keys, and the company details portals need.

HR admins connect plugins from Settings → Job boards. Keys are write-only. A connected plugin can be used for
jobs; "use for new jobs" decides whether new job ads include it by default. The careers page is built in.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import httpx
from pydantic import BaseModel, Field, field_validator

from app.boards.catalog import PLUGINS, PracticeNaukri, SAMPLE_NAUKRI_LISTS
from app.boards.plugin import BoardPluginSpec, PracticeBoard, missing_for
from app.integrations.common import mask, safe_error
from app.integrations.store import SecretStore
from app.storage import JsonStore

BUILT_IN = "careers_page"
NAUKRI_GROUP = {"naukri", "iimjobs", "hirist"}


class CompanyIn(BaseModel):
    name: str = Field("", max_length=120)
    website: str = Field("", max_length=200)
    careers_url: str = Field("", max_length=200)

    @field_validator("website", "careers_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not v.startswith("https://"):
            raise ValueError("Use an https:// address")
        return v


def _key(bid: str) -> str:
    return f"board:{bid}"


class BoardConnections:
    def __init__(self, store: SecretStore, company: JsonStore, lists: JsonStore,
                 http_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        self.store, self.company_store, self.lists_store, self.http_factory = store, company, lists, http_factory
        self._practice: dict[str, PracticeBoard] = {}
        self._migrate_old_naukri()

    def _migrate_old_naukri(self) -> None:
        old = self.store.get("naukri")
        if not old:
            return
        mode = {"practice": "practice", "staging": "sandbox", "production": "production"}.get(old.get("env"), "practice")
        for b in old.get("boards", ["naukri"]):
            if b in PLUGINS and not self.store.get(_key(b)):
                self.store.put(_key(b), {"values": {"mode": mode, "base_url": old.get("base_url", ""), "api_key": old.get("api_key", ""),
                                                    "secret_key": old.get("secret_key", ""), "listing_type": old.get("listing_type", "classified")},
                                         "default": True, "updated_by": old.get("updated_by"), "updated_at": old.get("updated_at")})
        self.store.delete("naukri")

    # ---- reading ----
    def spec(self, bid: str) -> BoardPluginSpec:
        if bid not in PLUGINS:
            raise KeyError(bid)
        return PLUGINS[bid]

    def saved(self, bid: str) -> dict[str, Any] | None:
        return self.store.get(_key(bid))

    def connected(self) -> list[str]:
        return [b for b in PLUGINS if b == BUILT_IN or self.saved(b)]

    def enabled(self) -> list[str]:
        """Boards jobs can be posted to."""
        return self.connected()

    def default_boards(self) -> list[str]:
        return [b for b in self.connected() if b == BUILT_IN or (self.saved(b) or {}).get("default", PLUGINS[b].default_on)]

    def company(self) -> dict[str, str]:
        return {"name": "", "website": "", "careers_url": "", **(self.company_store.load() or {})}

    def plugin(self, bid: str) -> Any | None:
        s = self.saved(bid)
        if bid == BUILT_IN or not s:
            return None
        spec = self.spec(bid)
        if s["values"].get("mode") == "practice":
            if bid not in self._practice:
                self._practice[bid] = (PracticeNaukri if bid in NAUKRI_GROUP else PracticeBoard)(spec)
            return self._practice[bid]
        http = self.http_factory() if self.http_factory else None
        return spec.factory(spec, s["values"], http)

    def missing(self, bid: str, draft: dict[str, Any]) -> list[str]:
        return missing_for(self.spec(bid), draft, self.company())

    def view(self) -> dict[str, Any]:
        out = []
        for bid, spec in PLUGINS.items():
            s = self.saved(bid)
            values = {}
            if s:
                for f in spec.fields:
                    v = s["values"].get(f.name, "")
                    values[f.name] = (mask(v) if v else None) if f.kind == "secret" else v
            mode = (s or {}).get("values", {}).get("mode")
            state = "built in" if bid == BUILT_IN else (f"connected · {mode}" if s else "not connected")
            out.append({**spec.public(), "connected": bid == BUILT_IN or bool(s), "mode": mode, "values": values, "state": state,
                        "default": bid == BUILT_IN or (s or {}).get("default", spec.default_on),
                        "has_lists": bid in NAUKRI_GROUP, "last_test": (s or {}).get("last_test"),
                        "updated_by": (s or {}).get("updated_by"), "updated_at": (s or {}).get("updated_at")})
        return {"boards": out, "company": self.company()}

    # ---- changing ----
    def save(self, bid: str, values: dict[str, Any], by: str) -> dict[str, Any]:
        spec = self.spec(bid)
        if bid == BUILT_IN:
            raise ValueError("The careers page is built in and has no settings.")
        old = self.saved(bid) or {}
        oldv = old.get("values", {})
        clean: dict[str, str] = {}
        for f in spec.fields:
            v = str(values.get(f.name) or "").strip()
            if not v and (f.kind == "secret" or oldv.get(f.name)):
                v = oldv.get(f.name, "")
            if not v and f.default:
                v = f.default
            if f.kind == "select" and v and v not in {o for o, _ in f.options}:
                raise ValueError(f"{f.label}: choose one of {', '.join(l for _, l in f.options)}")
            if f.kind == "url" and v and not v.startswith("https://"):
                raise ValueError(f"{f.label}: use an https:// address")
            clean[f.name] = v
        if clean.get("mode") != "practice":
            missing = [f.label for f in spec.fields if f.required and not clean.get(f.name)]
            if missing:
                raise ValueError("Missing: " + ", ".join(missing))
        self.store.put(_key(bid), {"values": clean, "default": old.get("default", spec.default_on), "updated_by": by,
                                   "updated_at": datetime.now(timezone.utc).isoformat(), "last_test": None})
        self._practice.pop(bid, None)
        return next(b for b in self.view()["boards"] if b["id"] == bid)

    def set_default(self, bid: str, on: bool) -> None:
        s = self.saved(bid)
        if not s:
            raise ValueError(f"Connect {self.spec(bid).name} first.")
        s["default"] = on
        self.store.put(_key(bid), s)

    def disconnect(self, bid: str) -> None:
        self.spec(bid)
        self.store.delete(_key(bid))
        self._practice.pop(bid, None)

    async def test(self, bid: str) -> dict[str, Any]:
        spec = self.spec(bid)
        plugin = self.plugin(bid)
        if plugin is None:
            raise ValueError(f"Connect {spec.name} first.")
        at = datetime.now(timezone.utc).isoformat()
        try:
            result = {"ok": True, "at": at, "message": (await plugin.test_connection())["message"]}
        except Exception as e:
            result = {"ok": False, "at": at, "message": safe_error(e, spec.name)}
        s = self.saved(bid)
        s["last_test"] = result
        self.store.put(_key(bid), s)
        return result

    def save_company(self, data: CompanyIn) -> dict[str, str]:
        self.company_store.save(data.model_dump())
        return self.company()

    # ---- reference lists (Naukri group) ----
    async def refresh_lists(self, bid: str) -> dict[str, Any]:
        plugin = self.plugin(bid)
        if plugin is None or not hasattr(plugin, "picklists"):
            raise ValueError(f"{self.spec(bid).name} has no reference lists, or isn't connected.")
        try:
            lists = await plugin.picklists()
        except Exception as e:
            raise ValueError(safe_error(e, self.spec(bid).name)) from e
        data = self.lists_store.load() or {}
        data[bid] = {"fetched_at": datetime.now(timezone.utc).isoformat(), "source": self.saved(bid)["values"]["mode"], "lists": lists}
        self.lists_store.save(data)
        return data[bid]

    def lists(self, bid: str) -> dict[str, Any]:
        return (self.lists_store.load() or {}).get(bid) or {"fetched_at": None, "source": None, "lists": {}}
