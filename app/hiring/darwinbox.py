"""Darwinbox Recruitment connector.

Darwinbox exposes recruitment APIs (requisitions, jobs, candidates) to customers on request. Third-party guides
describe an API key plus basic-auth credentials on your Darwinbox subdomain. Everything in the SPEC block is
PROVISIONAL until you have Darwinbox's API documentation for your account.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.boards.fields import description_html
from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.hiring.base import ConnectorSpec, FieldSpec, first, rows, split_name

# ---------------------------------------------------------------- SPEC (confirm with Darwinbox) ----
PATHS = {"create_requisition": "/recruitmentapi/requisition/create", "jobs": "/recruitmentapi/jobs/list",
         "add_candidate": "/recruitmentapi/candidate/add"}


def requisition_body(draft: dict[str, Any]) -> dict[str, Any]:
    return {"job_title": draft["title"], "job_description": description_html(draft), "location": draft["location"],
            "no_of_positions": draft.get("vacancies", 1), "min_experience": draft.get("experience_min"),
            "max_experience": draft.get("experience_max"), "skills": ", ".join(draft.get("key_skills", []))}
# ----------------------------------------------------------------------------------- end SPEC ----


class DarwinboxConnector:
    def __init__(self, subdomain: str, api_key: str, username: str, password: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([subdomain, api_key, username, password]):
            raise ConnectorNotConfigured("Darwinbox API details are not set")
        self.subdomain, self._api_key = subdomain, api_key
        self.http = http or httpx.AsyncClient(timeout=30, auth=(username, password))

    async def _call(self, path: str, body: dict[str, Any]) -> Any:
        r = await self.http.post(f"https://{self.subdomain}{path}", json={"api_key": self._api_key, **body})
        r.raise_for_status()
        return r.json() if r.content else {}

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        b = await self._call(PATHS["create_requisition"], requisition_body(draft))
        return {"job_id": str(first(b, "requisition_id", "job_id", "id")), "status": "open"}

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        raise VendorActionUnsupported("Publish the job to boards from Darwinbox", f"https://{self.subdomain}")

    async def close_job(self, job_id: str) -> dict[str, Any]:
        raise VendorActionUnsupported("Close the requisition in Darwinbox", f"https://{self.subdomain}")

    async def list_jobs(self) -> list[dict[str, Any]]:
        b = await self._call(PATHS["jobs"], {})
        return [{"id": str(first(j, "job_id", "id")), "title": first(j, "job_title", "title"), "status": "open", "boards": [], "applies": {}}
                for j in rows(b, "data", "jobs")]

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        fn, ln = split_name(candidate["name"])
        return await self._call(PATHS["add_candidate"], {"job_id": job_id, "first_name": fn, "last_name": ln,
                                                          "mobile": candidate.get("phone"), "source": source})

    async def test_connection(self) -> dict[str, Any]:
        jobs = await self.list_jobs()
        return {"message": f"Connected to Darwinbox ({self.subdomain}). {len(jobs)} job(s) visible."}


def _normalize(v: dict[str, str]) -> dict[str, str]:
    s = re.sub(r"^https?://", "", (v.get("subdomain") or "").strip().lower()).split("/")[0]
    if s and not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", s):
        raise ValueError("Use your Darwinbox address, e.g. yourcompany.darwinbox.in")
    return {**v, "subdomain": s}


SPEC = ConnectorSpec(
    id="darwinbox", name="Darwinbox",
    description="Requisitions, jobs and candidates in Darwinbox Recruitment.",
    fields=(FieldSpec("subdomain", "Darwinbox address", placeholder="yourcompany.darwinbox.in"),
            FieldSpec("api_key", "API key", "secret"),
            FieldSpec("username", "API user name"),
            FieldSpec("password", "API user password", "secret")),
    factory=lambda v, http: DarwinboxConnector(v["subdomain"], v["api_key"], v["username"], v["password"], http=http),
    capabilities=frozenset({"create_job", "list_jobs", "add_candidate"}),
    setup_steps=("Ask your Darwinbox account team to enable recruitment API access.",
                 "They issue an API key and API user credentials, and share the API documentation for your account.",
                 "Update the SPEC block in app/hiring/darwinbox.py from that documentation before connecting."),
    provisional=True, normalize=_normalize,
)
