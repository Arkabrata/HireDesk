"""Keka Hire connector. Endpoints follow Keka's public Hire API reference; check auth and response shapes
against Keka's sandbox before going live."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.hiring.base import ConnectorSpec, FieldSpec

# Keka's sandbox lives on kekademo.com. Confirm both hosts with Keka when they issue sandbox access.
KEKA_HOSTS = {"live": "keka.com", "sandbox": "kekademo.com"}


class KekaHireAdapter:
    def __init__(self, tenant: str | None, client_id: str | None, client_secret: str | None, api_key: str | None,
                 http: httpx.AsyncClient | None = None, env: str = "live") -> None:
        if not all([tenant, client_id, client_secret, api_key]):
            raise ConnectorNotConfigured("Keka Hire API credentials are not set")
        if env not in KEKA_HOSTS:
            raise ConnectorNotConfigured(f"Unknown Keka environment {env!r}")
        host = KEKA_HOSTS[env]
        self.env = env
        self.TOKEN_URL = f"https://login.{host}/connect/token"
        self.base = f"https://{tenant}.{host}/api/v1"
        self.ui = f"https://{tenant}.{host}"
        self._creds = {"client_id": client_id, "client_secret": client_secret, "api_key": api_key}
        # Keka's docs ask Python callers to set a User-Agent header.
        self.http = http or httpx.AsyncClient(timeout=20, headers={"User-Agent": "hiredesk/0.1"})
        self._token: str | None = None
        self._token_expiry = 0.0

    async def _auth_headers(self) -> dict[str, str]:
        if not self._token or time.time() > self._token_expiry - 60:
            r = await self.http.post(self.TOKEN_URL, data={"grant_type": "kekaapi", "scope": "kekaapi", **self._creds})
            r.raise_for_status()
            body = r.json()
            self._token, self._token_expiry = body["access_token"], time.time() + int(body.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    async def test_connection(self) -> dict[str, Any]:
        """Get a token and read one page of jobs. Raises on failure; never returns credentials."""
        r = await self.http.get(f"{self.base}/hire/jobs", params={"pageSize": 1}, headers=await self._auth_headers())
        r.raise_for_status()
        body = r.json()
        n = body.get("totalRecords", len(body.get("data", [])))
        return {"jobs_visible": n, "message": f"Connected to Keka {self.env}. {n} job(s) visible."}

    async def list_jobs(self) -> list[dict[str, Any]]:
        # Keka allows 50 requests a minute; production routes this through the Cloud Tasks limiter.
        r = await self.http.get(f"{self.base}/hire/jobs", headers=await self._auth_headers())
        r.raise_for_status()
        return r.json().get("data", [])

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        payload = {"firstName": candidate["name"], "phone": candidate.get("phone"), "source": source}
        r = await self.http.post(f"{self.base}/hire/jobs/{job_id}/candidate", json=payload, headers=await self._auth_headers())
        r.raise_for_status()
        return r.json()

    # Keka's public reference does not show job creation or board publishing.
    # Until Keka confirms endpoints, these hand the last click to a person.
    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        raise VendorActionUnsupported("Keka's API cannot create jobs yet; create it in Keka from the approved draft", f"{self.ui}/#/hire")

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        raise VendorActionUnsupported("Turn on the job boards for this job in Keka", f"{self.ui}/#/hire")

    async def close_job(self, job_id: str) -> dict[str, Any]:
        raise VendorActionUnsupported("Close the job in Keka", f"{self.ui}/#/hire")


def _normalize(v: dict[str, str]) -> dict[str, str]:
    t = re.sub(r"^https?://", "", (v.get("tenant") or "").strip().lower()).split(".keka")[0].split(".")[0]
    if t and not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", t):
        raise ValueError("Use only the company part of your Keka address, e.g. yourcompany")
    return {**v, "tenant": t}


SPEC = ConnectorSpec(
    id="keka", name="Keka Hire",
    description="Jobs and candidates in Keka. Keka's own integrations post to Naukri, LinkedIn and Indeed.",
    fields=(
        FieldSpec("env", "Environment", "select", options=(("sandbox", "Sandbox"), ("live", "Live")), default="sandbox"),
        FieldSpec("tenant", "Company address", placeholder="yourcompany", help="The part before .keka.com"),
        FieldSpec("client_id", "Client ID"),
        FieldSpec("client_secret", "Client secret", "secret"),
        FieldSpec("api_key", "API key", "secret"),
    ),
    factory=lambda v, http: KekaHireAdapter(v["tenant"], v["client_id"], v["client_secret"], v["api_key"], http=http, env=v.get("env") or "live"),
    capabilities=frozenset({"list_jobs", "add_candidate"}),
    setup_steps=("A Keka admin opens Global Settings → Integrations and Automation → API Access.",
                 "Create a key scoped to Hire only; copy the client ID, client secret and API key (shown once; max five keys).",
                 "Ask Keka support for sandbox access and test there first.",
                 "Keka's public API doesn't create or publish jobs, so those steps end with a link to finish in Keka."),
    normalize=_normalize,
)
