"""greytHR Recruit connector.

greytHR publishes REST APIs for Recruit (jobs, candidates, applications) at api-docs.greythr.com. Auth: an API
user's credentials get a token from the client-token endpoint; calls carry it in ACCESS-TOKEN with the company
domain in x-greythr-domain. Recruit paths and field names are PROVISIONAL (from greytHR's overview, not the
endpoint pages); confirm them in the SPEC block against api-docs.greythr.com before going live.
"""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx

from app.boards.fields import description_html
from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.hiring.base import ConnectorSpec, FieldSpec, TokenCache, first, rows, split_name

# ---------------------------------------------------------------- SPEC (confirm with greytHR) ----
TOKEN_URL = "https://api.greythr.com/oauth2/v2/client-token"
API_BASE = "https://api.greythr.com/recruit/v2"
PATHS = {"jobs": "/jobs", "job": "/jobs/{job_id}", "candidates": "/candidates", "applications": "/jobs/{job_id}/applications"}


def job_body(draft: dict[str, Any]) -> dict[str, Any]:
    return {"title": draft["title"], "description": description_html(draft), "location": draft["location"],
            "experienceMin": draft.get("experience_min"), "experienceMax": draft.get("experience_max"),
            "salaryMin": draft.get("salary_min_annual"), "salaryMax": draft.get("salary_max_annual"),
            "skills": draft.get("key_skills", []), "openings": draft.get("vacancies", 1), "referenceId": draft["draft_id"]}
# ----------------------------------------------------------------------------------- end SPEC ----


class GreytHRConnector:
    def __init__(self, domain: str, api_user: str, api_password: str, http: httpx.AsyncClient | None = None) -> None:
        if not (domain and api_user and api_password):
            raise ConnectorNotConfigured("greytHR API user details are not set")
        self.domain = domain
        self._basic = base64.b64encode(f"{api_user}:{api_password}".encode()).decode()
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._fetch_token)

    async def _fetch_token(self) -> tuple[str, int]:
        r = await self.http.post(TOKEN_URL, headers={"Authorization": f"Basic {self._basic}", "x-greythr-domain": self.domain})
        r.raise_for_status()
        b = r.json()
        return first(b, "access_token", "accessToken"), int(first(b, "expires_in", "expiresIn", default=3600))

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        h = {"ACCESS-TOKEN": await self.tokens.get(), "x-greythr-domain": self.domain}
        r = await self.http.request(method, API_BASE + path, headers=h, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        b = await self._call("POST", PATHS["jobs"], json=job_body(draft))
        return {"job_id": str(first(b, "jobId", "id", default=first(b.get("data", {}), "jobId", "id"))), "status": "open"}

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        raise VendorActionUnsupported("Publish this job to the boards from greytHR Recruit (its Naukri, Hirist and IIM integration)",
                                      f"https://{self.domain}")

    async def close_job(self, job_id: str) -> dict[str, Any]:
        raise VendorActionUnsupported("Close the job in greytHR Recruit", f"https://{self.domain}")

    async def list_jobs(self) -> list[dict[str, Any]]:
        b = await self._call("GET", PATHS["jobs"])
        return [{"id": str(first(j, "jobId", "id")), "title": first(j, "title", "jobTitle"), "status": str(first(j, "status", default="open")).lower(),
                 "boards": [], "applies": {}} for j in rows(b)]

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        fn, ln = split_name(candidate["name"])
        return await self._call("POST", PATHS["candidates"], json={"firstName": fn, "lastName": ln, "mobile": candidate.get("phone"),
                                                                    "source": source, "jobId": job_id})

    async def test_connection(self) -> dict[str, Any]:
        jobs = await self.list_jobs()
        return {"message": f"Connected to greytHR ({self.domain}). {len(jobs)} job(s) visible."}


def _normalize(v: dict[str, str]) -> dict[str, str]:
    d = re.sub(r"^https?://", "", (v.get("domain") or "").strip().lower()).rstrip("/")
    if d and not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", d):
        raise ValueError("Use your greytHR address, e.g. yourcompany.greythr.com")
    return {**v, "domain": d}


SPEC = ConnectorSpec(
    id="greythr", name="greytHR Recruit",
    description="Jobs, candidates and applications in greytHR Recruit. greytHR posts to Naukri, Hirist and IIM Jobs from its own screens.",
    fields=(FieldSpec("domain", "greytHR address", placeholder="yourcompany.greythr.com"),
            FieldSpec("api_user", "API user name"),
            FieldSpec("api_password", "API user password", "secret")),
    factory=lambda v, http: GreytHRConnector(v["domain"], v["api_user"], v["api_password"], http=http),
    capabilities=frozenset({"create_job", "list_jobs", "add_candidate"}),
    setup_steps=("A greytHR admin opens Settings → My Account → API Users → Create API User.",
                 "Give the API user the Recruit roles, then copy its user name and password here.",
                 "Publishing to boards and closing jobs end with a link to finish in greytHR."),
    docs_url="https://api-docs.greythr.com/", provisional=True, normalize=_normalize,
)
