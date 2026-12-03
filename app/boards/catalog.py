"""Every Indian job portal HireDesk can post to, as a plugin.

Field names and endpoint paths are what each portal's partner API is known or expected to use (from ATS vendors'
integration guides and the portals' developer pages). Plugins marked provisional need checking against the
portal's own spec when it issues access; for "API on request" portals the API address and paths are settings on
the plugin card, so they can be set from the portal's spec without code changes.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.boards.plugin import BoardPluginSpec, GenericBoard, PostingField as P, PracticeBoard, build_payload
from app.hiring.base import FieldSpec, first, rows

URL = lambda placeholder: FieldSpec("base_url", "API address", "url", placeholder=placeholder, help="From the portal (sandbox or production)")
KEY = FieldSpec("api_key", "API key", "secret")
PATHS = (FieldSpec("create_path", "Create-job path", required=False, placeholder="/jobs", help="From the portal's API spec"),
         FieldSpec("close_path", "Close-job path", required=False, placeholder="/jobs/{job_id}/close"),
         FieldSpec("applications_path", "Applications path", required=False, placeholder="/jobs/{job_id}/applications"),
         FieldSpec("test_path", "Connection-check path", required=False, placeholder="/me"))
ON_REQUEST_PATHS = {"create": ("POST", "/jobs"), "close": ("POST", "/jobs/{job_id}/close"),
                    "applications": ("GET", "/jobs/{job_id}/applications"), "test": ("GET", "/me")}


# ---------------------------------------------------------------- Naukri group (Zwayam Amplify) ----
NAUKRI_FIELDS = (
    P("title", "title", True), P("description", "description_html", True), P("nationalLocations", "cities", True),
    P("keySkills", "key_skills_csv", True), P("minExperience", "experience_min", True), P("maxExperience", "experience_max", True),
    P("currency", "currency"), P("minSalary", "salary_min_annual", True), P("maxSalary", "salary_max_annual", True),
    P("showSalary", "show_salary"), P("industry", "industry", True, "From Naukri's industry list"),
    P("functionalArea", "functional_area", note="From Naukri's list"), P("roleCode", "naukri_role", note="Depends on functional area"),
    P("workMode", "work_mode"), P("employmentType", "employment_type"), P("education", "education"), P("vacancies", "vacancies"),
    P("companyWebsite", "company_website", True), P("screeningQuestions", "screener_questions", note="Up to 10"),
    P("referenceId", "reference_id"),
)
NAUKRI_CONN = (URL("https://… (from Naukri)"), KEY, FieldSpec("secret_key", "Secret key", "secret"),
               FieldSpec("listing_type", "Listing type", "select", options=(("classified", "Classified"), ("hot", "Hot (premium)")), default="classified"))
SAMPLE_NAUKRI_LISTS = {
    "industries": ["Retail", "Textile & Apparel", "Fashion", "E-Commerce", "Logistics"],
    "functional_areas": ["Retail & B2C Sales", "Procurement & Supply Chain", "Merchandising, Retail & eCommerce", "Customer Success, Service & Operations"],
    "work_modes": ["On-site", "Hybrid", "Remote"],
    "education_courses": ["10th pass", "12th pass", "Any graduate", "Diploma", "MBA/PGDM"],
}


class AmplifyBoard(GenericBoard):
    """Naukri, iimjobs and Hirist through Zwayam Amplify: two key headers, the target board in the body,
    and Naukri's reference lists (industries, functional areas, ...)."""

    REFERENCE = {"industries": "/references/industries", "functional_areas": "/references/functional-areas",
                 "work_modes": "/references/work-modes", "education_courses": "/references/education/courses"}

    async def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.v["api_key"], "X-Secret-Key": self.v["secret_key"], "User-Agent": "hiredesk/0.1"}

    async def publish(self, draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
        body = build_payload(self.spec, draft, company, self.v)
        body.update(boards=[self.spec.id], jobType=self.v.get("listing_type", "classified"))
        b = await self._call("create", json=body)
        return {"board_job_id": str(first(b, "jobId", "id")), "url": first(b, "jobUrl", "url")}

    async def picklists(self) -> dict[str, list[str]]:
        out = {}
        for key, path in self.REFERENCE.items():
            r = await self.http.get(self.base + path, headers=await self._headers())
            r.raise_for_status()
            out[key] = sorted({str(first(x, "name", "label", default=x)) if isinstance(x, dict) else str(x) for x in rows(r.json())})
        return out


class PracticeNaukri(PracticeBoard):
    SAMPLE_LISTS = SAMPLE_NAUKRI_LISTS


def _amplify(spec: BoardPluginSpec, values: dict[str, str], http: Any) -> Any:
    return AmplifyBoard(spec, values, http)


AMPLIFY_PATHS = {"create": ("POST", "/jobs/strict"), "close": ("POST", "/jobs/{job_id}/unpublish"),
                 "applications": ("GET", "/jobs/{job_id}/applications"), "test": ("GET", "/references/industries")}
NAUKRI_STEPS = ("Ask your Naukri account manager for Zwayam Amplify API access (a paid add-on). One contract can cover naukri.com, iimjobs and Hirist.",
                "Naukri sends the sandbox and production API addresses, an API key, a secret key and the API spec.",
                "Use the same keys on the Naukri, iimjobs and Hirist cards if your contract covers all three.",
                "Connect in Sandbox, test, post one job, then switch to Production.")


def naukri_group(board_id: str, name: str, audience: str, default_on: bool) -> BoardPluginSpec:
    return BoardPluginSpec(board_id, name, audience, "partner", NAUKRI_CONN, NAUKRI_FIELDS, paths=AMPLIFY_PATHS,
                           setup_steps=NAUKRI_STEPS, docs_url="https://developers.zwayam.com/amplify", factory=_amplify, default_on=default_on)


# ---------------------------------------------------------------- Indeed (Job Sync, GraphQL) ----
INDEED_MUTATION = "mutation CreateJob($input: CreateSourcedJobPostingsInput!) { jobsIngest { createSourcedJobPostings(input: $input) { results { jobPosting { sourcedPostingId } } } } }"


class IndeedBoard(GenericBoard):
    async def publish(self, draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
        job = build_payload(self.spec, draft, company, self.v)
        r = await self.http.post(self.base + "/graphql", headers=await self._headers(),
                                 json={"query": INDEED_MUTATION, "variables": {"input": {"jobPostings": [job]}}})
        r.raise_for_status()
        res = (((r.json().get("data") or {}).get("jobsIngest") or {}).get("createSourcedJobPostings") or {}).get("results") or [{}]
        return {"board_job_id": str(first((res[0] or {}).get("jobPosting") or {}, "sourcedPostingId", default=draft["draft_id"])), "url": None}

    async def close(self, board_job_id: str) -> None:
        r = await self.http.post(self.base + "/graphql", headers=await self._headers(), json={
            "query": "mutation Expire($input: ExpireSourcedJobsBySourcedPostingIdInput!) { jobsIngest { expireSourcedJobsBySourcedPostingId(input: $input) { results { trackingKey } } } }",
            "variables": {"input": {"jobs": [{"sourcedPostingId": board_job_id}]}}})
        r.raise_for_status()

    async def applications(self, board_job_id: str) -> list[dict[str, Any]]:
        return []  # Indeed Apply posts applications to your endpoint (webhook), not by polling

    async def test_connection(self) -> dict[str, Any]:
        await self.tokens.get()
        return {"message": "Indeed accepted the client credentials."}


class LinkedInBoard(GenericBoard):
    """LinkedIn closes a posting by sending it again with operation type CLOSE."""

    async def close(self, board_job_id: str) -> None:
        await self._call("close", json={"elements": [{"externalJobPostingId": board_job_id, "jobPostingOperationType": "CLOSE",
                                                      "integrationContext": f"urn:li:organization:{self.v.get('organization_id')}"}]})

    async def publish(self, draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
        out = await super().publish(draft, company)
        return {**out, "board_job_id": draft["draft_id"]}  # LinkedIn keys postings by our external id


# ---------------------------------------------------------------- the catalogue ----
def _generic(spec, values, http):
    return GenericBoard(spec, values, http)


PLUGINS: dict[str, BoardPluginSpec] = {s.id: s for s in (
    naukri_group("naukri", "Naukri", "All roles; India's largest pool", True),
    BoardPluginSpec(
        "indeed", "Indeed", "Store and warehouse roles", "ats_partner",
        (FieldSpec("base_url", "API address", "url", default="https://apis.indeed.com"), FieldSpec("client_id", "Client ID"),
         FieldSpec("client_secret", "Client secret", "secret"), FieldSpec("employer_id", "Employer ID", help="Your Indeed employer account")),
        (P("title", "title", True), P("description", "description_html", True), P("location.city", "city", True),
         P("location.country", "=IN"), P("companyName", "company_name", True), P("sourcedPostingId", "reference_id", True),
         P("datePublished", "posted_at"), P("url", "apply_url", True, "Where candidates apply"), P("jobTypes", "employment_type"),
         P("salary.minimum", "salary_min_annual"), P("salary.maximum", "salary_max_annual"), P("salary.currency", "currency"),
         P("salary.period", "=YEAR"), P("employerId", "={employer_id}")),
        auth="bearer_client_credentials", token_url="{base_url}/oauth/v2/tokens",
        setup_steps=("Indeed gives its Job Sync API to approved ATS and job-distribution partners.",
                     "Apply in Indeed's Partner Console; once approved, copy the client ID and client secret here.",
                     "Indeed Apply can send applications straight to HireDesk; that needs a webhook set up with Indeed."),
        docs_url="https://docs.indeed.com/job-sync-api/integrate-with-job-sync-api", factory=lambda s, v, h: IndeedBoard(s, v, h)),
    BoardPluginSpec(
        "linkedin", "LinkedIn", "Head-office roles", "ats_partner",
        (FieldSpec("base_url", "API address", "url", default="https://api.linkedin.com"), FieldSpec("client_id", "Client ID"),
         FieldSpec("client_secret", "Client secret", "secret"),
         FieldSpec("organization_id", "Company page ID", help="The number in your LinkedIn company page admin URL")),
        (P("externalJobPostingId", "reference_id", True), P("title", "title", True), P("description", "description_html", True),
         P("location", "location", True), P("companyApplyUrl", "apply_url", True), P("employmentStatus", "employment_type"),
         P("integrationContext", "=urn:li:organization:{organization_id}", True), P("jobPostingOperationType", "=CREATE")),
        auth="bearer_client_credentials", token_url="https://www.linkedin.com/oauth/v2/accessToken", wrap="elements",
        paths={"create": ("POST", "/v2/simpleJobPostings"), "close": ("POST", "/v2/simpleJobPostings"), "test": ("GET", "/v2/me")},
        setup_steps=("LinkedIn's Job Posting API is for LinkedIn Talent Solutions partners; a Premium account doesn't include it.",
                     "Apply through LinkedIn's partner request form, or use an ATS partner that posts for you.",
                     "Once approved, copy the client ID and secret and your company page ID here."),
        docs_url="https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview", factory=lambda s, v, h: LinkedInBoard(s, v, h)),
    naukri_group("iimjobs", "iimjobs", "Head-office management roles", False),
    naukri_group("hirist", "Hirist", "Tech roles at head office", False),
    *[BoardPluginSpec(
        bid, name, audience, "on_request", (URL(f"https://api.{domain}/…"), KEY, *PATHS), fields,
        paths=ON_REQUEST_PATHS,
        setup_steps=(f"{name} doesn't publish an employer API. Ask your {name} account manager for partner API access and its spec.",
                     "Enter the API address and key, and the paths from their spec. Field names below are the usual ones; "
                     "check them against the spec."),
        factory=_generic, default_on=False)
      for bid, name, audience, domain, fields in (
        ("apna", "apna", "Store staff and warehouse, local hiring", "apna.co",
         (P("title", "title", True), P("description", "description_text", True), P("city", "city", True), P("area", "location"),
          P("salaryMin", "salary_min_monthly", True, "Monthly"), P("salaryMax", "salary_max_monthly", True, "Monthly"),
          P("openings", "vacancies"), P("education", "education"), P("experienceMin", "experience_min"),
          P("experienceMax", "experience_max"), P("jobType", "employment_type"), P("companyName", "company_name", True),
          P("referenceId", "reference_id"))),
        ("workindia", "WorkIndia", "Store staff and warehouse, local hiring", "workindia.in",
         (P("title", "title", True), P("description", "description_text", True), P("city", "city", True), P("locality", "location"),
          P("salary_min", "salary_min_monthly", True, "Monthly"), P("salary_max", "salary_max_monthly", True, "Monthly"),
          P("vacancies", "vacancies"), P("qualification", "education"), P("company_name", "company_name", True),
          P("reference_id", "reference_id"))),
        ("foundit", "foundit (Monster)", "Mid-level roles", "foundit.in",
         (P("title", "title", True), P("description", "description_html", True), P("locations", "cities", True),
          P("skills", "key_skills", True), P("minExperience", "experience_min"), P("maxExperience", "experience_max"),
          P("minSalary", "salary_min_annual"), P("maxSalary", "salary_max_annual"), P("industry", "industry"),
          P("employmentType", "employment_type"), P("companyName", "company_name", True), P("referenceId", "reference_id"))),
        ("shine", "Shine", "Mid-level roles", "shine.com",
         (P("job_title", "title", True), P("job_description", "description_html", True), P("location", "city", True),
          P("skills", "key_skills_csv", True), P("min_exp", "experience_min"), P("max_exp", "experience_max"),
          P("min_salary", "salary_min_annual"), P("max_salary", "salary_max_annual"), P("industry", "industry"),
          P("company_name", "company_name", True), P("reference_id", "reference_id"))),
        ("cutshort", "Cutshort", "Tech and product roles", "cutshort.io",
         (P("title", "title", True), P("description", "description_html", True), P("locations", "cities", True),
          P("skills", "key_skills", True), P("minExperience", "experience_min"), P("maxExperience", "experience_max"),
          P("minSalary", "salary_min_annual"), P("maxSalary", "salary_max_annual"), P("workMode", "work_mode"),
          P("companyName", "company_name", True), P("externalId", "reference_id"))),
        ("instahyre", "Instahyre", "Tech roles", "instahyre.com",
         (P("title", "title", True), P("description", "description_html", True), P("location", "city", True),
          P("skills", "key_skills", True), P("min_experience", "experience_min"), P("max_experience", "experience_max"),
          P("min_ctc", "salary_min_annual"), P("max_ctc", "salary_max_annual"), P("company_name", "company_name", True),
          P("reference_id", "reference_id"))),
        ("internshala", "Internshala", "Interns and freshers", "internshala.com",
         (P("title", "title", True), P("description", "description_text", True), P("location", "city", True),
          P("stipend_min", "salary_min_monthly", note="Monthly"), P("stipend_max", "salary_max_monthly", note="Monthly"),
          P("openings", "vacancies"), P("skills", "key_skills"), P("company_name", "company_name", True),
          P("reference_id", "reference_id"))),
      )],
    BoardPluginSpec("careers_page", "Careers page", "Everyone; web chat and WhatsApp", "built_in", (),
                    (P("title", "title", True), P("description", "description_html", True), P("location", "location", True)),
                    provisional=False, setup_steps=("Built in: every job is listed on HireDesk's careers page and WhatsApp assistant.",)),
)}
