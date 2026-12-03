"""Zoho Recruit connector (API v2).

Documented by Zoho: OAuth 2.0 with a refresh token, the token sent as "Zoho-oauthtoken", modules at
recruit.zoho.<dc>/recruit/v2 (Job_Openings, Candidates), and PUT /Candidates/actions/associate to link a
candidate to a job opening. Field API names vary by Zoho edition and layout, so the mapping in the SPEC block
is PROVISIONAL; check it with Zoho's fields API for your account.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.boards.fields import description_html
from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.hiring.base import ConnectorSpec, FieldSpec, TokenCache, first, rows, split_name

DATA_CENTRES = (("in", "India (zoho.in)"), ("com", "US (zoho.com)"), ("eu", "Europe (zoho.eu)"), ("com.au", "Australia (zoho.com.au)"))


# ---------------------------------------------------------------- SPEC (check with Zoho's fields API) ----
def job_opening(draft: dict[str, Any]) -> dict[str, Any]:
    return {"Posting_Title": draft["title"], "Job_Description": description_html(draft),
            "City": draft["location"].split(",")[-1].strip(), "Industry": draft.get("industry"),
            "Work_Experience": f"{draft.get('experience_min', 0)}-{draft.get('experience_max', 0)} years",
            "Salary": draft.get("pay_band"), "Number_of_Positions": str(draft.get("vacancies", 1)),
            "Job_Opening_Status": "In-progress", "Job_Type": "Full time"}


CLOSED_STATUS = "Filled"
# ----------------------------------------------------------------------------------- end SPEC ----


class ZohoRecruitConnector:
    def __init__(self, dc: str, client_id: str, client_secret: str, refresh_token: str, http: httpx.AsyncClient | None = None) -> None:
        if not all([dc, client_id, client_secret, refresh_token]):
            raise ConnectorNotConfigured("Zoho Recruit API details are not set")
        self.dc = dc
        self.base = f"https://recruit.zoho.{dc}/recruit/v2"
        self._client = (client_id, client_secret, refresh_token)
        self.http = http or httpx.AsyncClient(timeout=30)
        self.tokens = TokenCache(self._fetch_token)

    async def _fetch_token(self) -> tuple[str, int]:
        cid, secret, refresh = self._client
        r = await self.http.post(f"https://accounts.zoho.{self.dc}/oauth/v2/token",
                                 params={"grant_type": "refresh_token", "client_id": cid, "client_secret": secret, "refresh_token": refresh})
        r.raise_for_status()
        b = r.json()
        if "access_token" not in b:
            raise httpx.HTTPStatusError("Zoho token error", request=r.request, response=httpx.Response(401, request=r.request))
        return b["access_token"], int(b.get("expires_in", 3600))

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        r = await self.http.request(method, self.base + path, headers={"Authorization": f"Zoho-oauthtoken {await self.tokens.get()}"}, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}

    @staticmethod
    def _id(body: Any) -> str:
        return str(first(first(rows(body)[0] if rows(body) else {}, "details", default={}), "id"))

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        return {"job_id": self._id(await self._call("POST", "/Job_Openings", json={"data": [job_opening(draft)]})), "status": "open"}

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        raise VendorActionUnsupported("Publish the job opening to boards from Zoho Recruit", f"https://recruit.zoho.{self.dc}")

    async def close_job(self, job_id: str) -> dict[str, Any]:
        await self._call("PUT", f"/Job_Openings/{job_id}", json={"data": [{"Job_Opening_Status": CLOSED_STATUS}]})
        return {"job_id": job_id, "status": "closed"}

    async def list_jobs(self) -> list[dict[str, Any]]:
        b = await self._call("GET", "/Job_Openings", params={"per_page": 100})
        return [{"id": str(j.get("id")), "title": j.get("Posting_Title"), "status": "closed" if j.get("Job_Opening_Status") == CLOSED_STATUS else "open",
                 "boards": [], "applies": {}} for j in rows(b)]

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        fn, ln = split_name(candidate["name"])
        cid = self._id(await self._call("POST", "/Candidates", json={"data": [{"First_Name": fn, "Last_Name": ln or fn,
                                                                                 "Mobile": candidate.get("phone"), "Source": source}]}))
        await self._call("PUT", "/Candidates/actions/associate", json={"data": [{"ids": [cid], "jobids": [job_id], "comments": "Added by HireDesk"}]})
        return {"job_id": job_id, "candidate_id": cid, "source": source}

    async def test_connection(self) -> dict[str, Any]:
        jobs = await self.list_jobs()
        return {"message": f"Connected to Zoho Recruit (zoho.{self.dc}). {len(jobs)} job opening(s) visible."}


SPEC = ConnectorSpec(
    id="zoho_recruit", name="Zoho Recruit",
    description="Job openings and candidates in Zoho Recruit, including closing openings. Zoho posts to boards from its own screens.",
    fields=(FieldSpec("dc", "Data centre", "select", options=DATA_CENTRES, default="in"),
            FieldSpec("client_id", "Client ID"),
            FieldSpec("client_secret", "Client secret", "secret"),
            FieldSpec("refresh_token", "Refresh token", "secret", help="Generated with scope ZohoRecruit.modules.ALL")),
    factory=lambda v, http: ZohoRecruitConnector(v["dc"], v["client_id"], v["client_secret"], v["refresh_token"], http=http),
    capabilities=frozenset({"create_job", "close_job", "list_jobs", "add_candidate"}),
    setup_steps=("In Zoho's API console for your data centre, register a self client.",
                 "Generate a grant token with scope ZohoRecruit.modules.ALL and exchange it for a refresh token.",
                 "Paste the client ID, client secret and refresh token here."),
    docs_url="https://www.zoho.com/recruit/developer-guide/apiv2/oauth-overview.html", provisional=True,
)
