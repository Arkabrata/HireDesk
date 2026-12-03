"""Workday Recruiting connector.

Workday's REST APIs are per tenant: a Workday admin registers an API client for integrations (client ID and
secret, plus a refresh token tied to an integration system user). Job requisitions are created through
Workday's own business process, so this connector reads job postings and adds candidates; creating, publishing
and closing jobs end with a hand-off to Workday. Token and Recruiting paths are PROVISIONAL; confirm them in the
SPEC block against your tenant's REST API directory.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.hiring.base import ConnectorSpec, FieldSpec, TokenCache, first, rows, split_name

# ---------------------------------------------------------------- SPEC (confirm with your Workday tenant) ----
TOKEN_PATH = "/ccx/oauth2/{tenant}/token"
API_BASE = "/ccx/api/recruiting/v4/{tenant}"
PATHS = {"postings": "/jobPostings", "prospects": "/prospects"}


def prospect_body(job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
    fn, ln = split_name(candidate["name"])
    return {"candidate": {"name": {"firstName": fn, "lastName": ln}, "phone": candidate.get("phone")},
            "jobPosting": {"id": job_id}, "source": {"descriptor": source}}
# ----------------------------------------------------------------------------------- end SPEC ----


class WorkdayConnector:
    def __init__(self, host: str, tenant: str, client_id: str, client_secret: str, refresh_token: str,
                 http: httpx.AsyncClient | None = None) -> None:
        if not all([host, tenant, client_id, client_secret, refresh_token]):
            raise ConnectorNotConfigured("Workday API client details are not set")
        self.host, self.tenant = host, tenant
        self._client = (client_id, client_secret, refresh_token)
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._fetch_token)

    async def _fetch_token(self) -> tuple[str, int]:
        cid, secret, refresh = self._client
        r = await self.http.post(f"https://{self.host}{TOKEN_PATH.format(tenant=self.tenant)}",
                                 data={"grant_type": "refresh_token", "refresh_token": refresh}, auth=(cid, secret))
        r.raise_for_status()
        b = r.json()
        return b["access_token"], int(b.get("expires_in", 3600))

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        url = f"https://{self.host}{API_BASE.format(tenant=self.tenant)}{path}"
        r = await self.http.request(method, url, headers={"Authorization": f"Bearer {await self.tokens.get()}"}, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}

    def _handoff(self, what: str) -> VendorActionUnsupported:
        return VendorActionUnsupported(f"{what} in Workday (requisitions go through Workday's own approval process)", None)

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        raise self._handoff("Create the job requisition from the approved draft")

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        raise self._handoff("Post the requisition to job boards")

    async def close_job(self, job_id: str) -> dict[str, Any]:
        raise self._handoff("Close the requisition")

    async def list_jobs(self) -> list[dict[str, Any]]:
        b = await self._call("GET", PATHS["postings"], params={"limit": 100})
        return [{"id": str(first(j, "id")), "title": first(j, "title", "descriptor"), "status": "open", "boards": [], "applies": {}}
                for j in rows(b)]

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        return await self._call("POST", PATHS["prospects"], json=prospect_body(job_id, candidate, source))

    async def test_connection(self) -> dict[str, Any]:
        jobs = await self.list_jobs()
        return {"message": f"Connected to Workday tenant {self.tenant}. {len(jobs)} job posting(s) visible."}


def _normalize(v: dict[str, str]) -> dict[str, str]:
    host = re.sub(r"^https?://", "", (v.get("host") or "").strip().lower()).split("/")[0]
    if host and not re.fullmatch(r"[a-z0-9.-]+\.workday\.com", host):
        raise ValueError("Use your Workday API host, e.g. wd3-services1.myworkday.com")
    return {**v, "host": host, "tenant": (v.get("tenant") or "").strip()}


SPEC = ConnectorSpec(
    id="workday", name="Workday Recruiting",
    description="Reads job postings and adds candidates in your Workday tenant. Requisitions stay in Workday's own approval flow.",
    fields=(FieldSpec("host", "API host", placeholder="wd3-services1.myworkday.com"),
            FieldSpec("tenant", "Tenant name", placeholder="yourcompany"),
            FieldSpec("client_id", "Client ID"),
            FieldSpec("client_secret", "Client secret", "secret"),
            FieldSpec("refresh_token", "Refresh token", "secret", help="From the API client registered for integrations")),
    factory=lambda v, http: WorkdayConnector(v["host"], v["tenant"], v["client_id"], v["client_secret"], v["refresh_token"], http=http),
    capabilities=frozenset({"list_jobs", "add_candidate"}),
    setup_steps=("Your Workday admin registers an API client for integrations, with Recruiting scope, tied to an integration system user.",
                 "They copy the client ID, client secret, refresh token, API host and tenant name here.",
                 "Creating, publishing and closing requisitions stay in Workday; the agents hand those steps to a person."),
    provisional=True, normalize=_normalize,
)
