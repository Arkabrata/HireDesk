"""What every hiring-system connector (Keka, greytHR, Workday, Zoho Recruit, Darwinbox, ...) provides.

A connector is one file: a class with the HiringSystem methods plus test_connection(), and a ConnectorSpec
that tells the console which settings to ask for and what the connector can do. The agents only see the
HiringSystem methods, so adding an HRMS never touches them.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

import httpx

from app.connectors.base import HiringSystem  # create_job, publish_job, close_job, list_jobs, add_candidate

Capability = Literal["create_job", "publish_to_boards", "close_job", "list_jobs", "add_candidate"]
ALL_CAPABILITIES: tuple[Capability, ...] = ("create_job", "publish_to_boards", "close_job", "list_jobs", "add_candidate")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    kind: Literal["text", "secret", "select", "url"] = "text"
    required: bool = True
    options: tuple[tuple[str, str], ...] = ()  # (value, label) for selects
    help: str = ""
    placeholder: str = ""
    default: str = ""


@dataclass(frozen=True)
class ConnectorSpec:
    id: str
    name: str
    description: str
    fields: tuple[FieldSpec, ...]
    factory: Callable[[dict[str, str], httpx.AsyncClient | None], Any]
    capabilities: frozenset[str]
    setup_steps: tuple[str, ...] = ()
    docs_url: str | None = None
    provisional: bool = False  # True: endpoint paths or field names still need checking against the vendor's spec
    normalize: Callable[[dict[str, str]], dict[str, str]] | None = None

    @property
    def secret_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.kind == "secret"]

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "description": self.description, "provisional": self.provisional,
                "capabilities": sorted(self.capabilities), "docs_url": self.docs_url, "setup_steps": list(self.setup_steps),
                "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "required": f.required, "help": f.help,
                            "placeholder": f.placeholder, "default": f.default,
                            "options": [{"value": v, "label": l} for v, l in f.options]} for f in self.fields]}


class TokenCache:
    """Caches an OAuth access token until a minute before it expires."""

    def __init__(self, fetch: Callable[[], Awaitable[tuple[str, int]]]) -> None:
        self._fetch, self._token, self._expiry = fetch, None, 0.0

    async def get(self) -> str:
        if not self._token or time.time() > self._expiry - 60:
            token, ttl = await self._fetch()
            self._token, self._expiry = token, time.time() + ttl
        return self._token


def first(d: Any, *keys: str, default: Any = None) -> Any:
    """First present key from a vendor response (vendors name the same thing differently)."""
    if isinstance(d, dict):
        for k in keys:
            if d.get(k) not in (None, ""):
                return d[k]
    return default


def rows(body: Any, *keys: str) -> list[dict[str, Any]]:
    if isinstance(body, list):
        return body
    for k in keys or ("data", "items", "results", "records"):
        if isinstance(body, dict) and isinstance(body.get(k), list):
            return body[k]
    return []


def split_name(name: str) -> tuple[str, str]:
    parts = (name or "").strip().split()
    return (" ".join(parts[:-1]) or parts[0], parts[-1]) if len(parts) > 1 else ((parts[0] if parts else ""), "")
