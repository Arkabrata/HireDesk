"""Job-board plugins. One plugin per portal: its connection fields, its posting fields, and how to call it.

Most portals are served by GenericBoard, driven entirely by the plugin's spec (auth style, endpoints, field
mapping). A portal with an unusual API gets its own class (Naukri's Amplify, Indeed's GraphQL). Every plugin also
runs in Practice mode with no keys.
"""

from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Literal

import httpx

from app.boards.fields import SOURCES, job_fields
from app.hiring.base import FieldSpec, TokenCache, first, rows

ApiAccess = Literal["partner", "ats_partner", "on_request", "built_in"]
ACCESS_LABEL = {"partner": "Partner API: keys from your account manager", "ats_partner": "Partner API: keys from the portal's partner console",
                "on_request": "API on request: ask the portal for access and its spec", "built_in": "Built into HireDesk"}
Auth = Literal["api_key_header", "bearer_client_credentials", "basic", "none"]

MODE = FieldSpec("mode", "Mode", "select", options=(("practice", "Practice (sample, no keys)"), ("sandbox", "Sandbox"),
                                                    ("production", "Production")), default="practice")


@dataclass(frozen=True)
class PostingField:
    api_name: str   # the portal's field name; dots make nested objects, e.g. "location.city"
    source: str     # a key of app/boards/fields.py SOURCES, or "=literal"
    required: bool = False
    note: str = ""


@dataclass(frozen=True)
class BoardPluginSpec:
    id: str
    name: str
    audience: str
    access: ApiAccess
    connection: tuple[FieldSpec, ...]            # besides Mode
    posting_fields: tuple[PostingField, ...]
    auth: Auth = "api_key_header"
    api_key_header: str = "X-Api-Key"
    token_url: str | None = None                  # for bearer_client_credentials; may contain {base_url}
    paths: dict[str, tuple[str, str]] = field(default_factory=dict)  # create, close, applications, test -> (METHOD, path)
    wrap: str | None = None                       # put the job inside {"<wrap>": [job]}
    id_keys: tuple[str, ...] = ("jobId", "id", "job_id")
    url_keys: tuple[str, ...] = ("url", "jobUrl", "job_url")
    setup_steps: tuple[str, ...] = ()
    docs_url: str | None = None
    provisional: bool = True                      # endpoint paths / field names still to confirm with the portal
    factory: Callable[["BoardPluginSpec", dict[str, str], Any], Any] | None = None
    default_on: bool = True                       # used for new jobs once connected

    @property
    def fields(self) -> tuple[FieldSpec, ...]:
        return () if self.access == "built_in" else (MODE, *self.connection)

    @property
    def required_sources(self) -> list[str]:
        return [f.source for f in self.posting_fields if f.required and not f.source.startswith("=")]

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "audience": self.audience, "access": self.access, "access_label": ACCESS_LABEL[self.access],
                "provisional": self.provisional, "docs_url": self.docs_url, "setup_steps": list(self.setup_steps),
                "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "required": f.required, "help": f.help,
                            "placeholder": f.placeholder, "default": f.default, "options": [{"value": v, "label": l} for v, l in f.options]}
                           for f in self.fields],
                "posting_fields": [{"api_name": p.api_name, "from": SOURCES.get(p.source, p.source.lstrip("=")), "source": p.source,
                                    "required": p.required, "note": p.note} for p in self.posting_fields]}


def build_payload(spec: BoardPluginSpec, draft: dict[str, Any], company: dict[str, str], conn: dict[str, str] | None = None) -> dict[str, Any]:
    values = job_fields(draft, company)
    body: dict[str, Any] = {}
    safe_conn = {k: v for k, v in (conn or {}).items() if k not in {"api_key", "secret_key", "client_secret", "password"}}
    for p in spec.posting_fields:
        if p.source.startswith("="):
            try:
                v = p.source[1:].format(**safe_conn)
            except KeyError:
                v = p.source[1:]
        else:
            v = values.get(p.source)
        if v is None or v == "" or v == []:
            continue
        node = body
        *parents, leaf = p.api_name.split(".")
        for k in parents:
            node = node.setdefault(k, {})
        node[leaf] = v
    return {spec.wrap: [body]} if spec.wrap else body


def missing_for(spec: BoardPluginSpec, draft: dict[str, Any], company: dict[str, str]) -> list[str]:
    values = job_fields(draft, company)
    return [p.source for p in spec.posting_fields
            if p.required and not p.source.startswith("=") and values.get(p.source) in (None, "", [])]


class GenericBoard:
    """A portal's partner API, driven by its spec."""

    def __init__(self, spec: BoardPluginSpec, values: dict[str, str], http: httpx.AsyncClient | None = None) -> None:
        self.spec, self.v = spec, values
        self.base = (values.get("base_url") or "").rstrip("/")
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._token) if spec.auth == "bearer_client_credentials" else None

    async def _token(self) -> tuple[str, int]:
        url = (self.spec.token_url or "{base_url}/oauth/token").format(base_url=self.base)
        r = await self.http.post(url, data={"grant_type": "client_credentials"}, auth=(self.v["client_id"], self.v["client_secret"]))
        r.raise_for_status()
        b = r.json()
        return b["access_token"], int(b.get("expires_in", 3600))

    async def _headers(self) -> dict[str, str]:
        h = {"User-Agent": "hiredesk/0.1"}
        if self.spec.auth == "api_key_header":
            h[self.spec.api_key_header] = self.v["api_key"]
        elif self.spec.auth == "bearer_client_credentials":
            h["Authorization"] = f"Bearer {await self.tokens.get()}"
        elif self.spec.auth == "basic":
            h["Authorization"] = "Basic " + base64.b64encode(f"{self.v['username']}:{self.v['password']}".encode()).decode()
        return h

    async def _call(self, op: str, json: Any = None, **path: str) -> Any:
        method, template = self.spec.paths[op]
        template = self.v.get(f"{op}_path") or template  # portals configured from their own spec override paths
        url = self.base + template.format(**path, **{k: v for k, v in self.v.items() if k not in {"api_key", "client_secret", "password"}})
        r = await self.http.request(method, url, json=json, headers=await self._headers())
        r.raise_for_status()
        return r.json() if r.content else {}

    async def publish(self, draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
        b = await self._call("create", json=build_payload(self.spec, draft, company, self.v))
        data = b if not isinstance(b, dict) or not isinstance(b.get("data"), dict) else b["data"]
        first_row = rows(b)[0] if rows(b) else {}
        return {"board_job_id": str(first(data, *self.spec.id_keys, default=first(first_row, *self.spec.id_keys))),
                "url": first(data, *self.spec.url_keys, default=first(first_row, *self.spec.url_keys))}

    async def close(self, board_job_id: str) -> None:
        await self._call("close", job_id=board_job_id)

    async def applications(self, board_job_id: str) -> list[dict[str, Any]]:
        if "applications" not in self.spec.paths:
            return []
        b = await self._call("applications", job_id=board_job_id)
        return [{"id": str(first(a, "applicationId", "id")), "name": first(a, "name", "candidateName", "fullName", default=""),
                 "phone": first(a, "mobile", "phone", "phoneNumber"), "email": first(a, "email")} for a in rows(b, "data", "applications", "elements")]

    async def test_connection(self) -> dict[str, Any]:
        await self._call("test")
        return {"message": f"Connected to {self.spec.name} ({self.v.get('mode')})."}


class PracticeBoard:
    """Any portal in Practice mode: accepts posts, returns sample applications, never leaves this machine."""

    SAMPLE_LISTS: dict[str, list[str]] = {}

    def __init__(self, spec: BoardPluginSpec) -> None:
        self.spec = spec
        self.posted: dict[str, dict[str, Any]] = {}
        self.closed: set[str] = set()

    async def publish(self, draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
        job_id = f"{self.spec.id}_{uuid.uuid4().hex[:8]}"
        self.posted[job_id] = {"payload": build_payload(self.spec, draft, company), "at": datetime.now(timezone.utc).isoformat()}
        return {"board_job_id": job_id, "url": f"https://practice.local/{self.spec.id}/{job_id}"}

    async def close(self, board_job_id: str) -> None:
        self.closed.add(board_job_id)

    async def applications(self, board_job_id: str) -> list[dict[str, Any]]:
        if board_job_id not in self.posted or board_job_id in self.closed:
            return []
        tail = board_job_id[-4:]
        return [{"id": f"{board_job_id}-a1", "name": f"Sample {self.spec.name} Applicant {tail}", "phone": "+91 90000 10001", "email": None}]

    async def test_connection(self) -> dict[str, Any]:
        return {"message": f"Practice mode: {self.spec.name} posts stay on this computer."}

    async def picklists(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self.SAMPLE_LISTS.items()}
