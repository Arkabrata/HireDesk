"""The HR agent's tools. Read tools run at once; anything that posts, spends, downloads or
messages is marked needs_approval and waits in the approval queue."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.connectors.base import ConnectorNotConfigured, VendorActionUnsupported
from app.connectors.linkedin import build_boolean_search
from app.guards.fairness import check_text
from app.jd.pay import annual_range
from app.talent_pool.search import TalentFilters
from app.tools.registry import Tool, ToolContext, ToolError, ToolRegistry
from app.tools.roles import Role

BoardIds = Field(description="Board ids from list_job_boards, e.g. naukri, indeed, linkedin, apna")


def check_boards(boards: list[str], ctx: ToolContext) -> list[str]:
    from app.boards.catalog import PLUGINS
    unknown = [b for b in boards if b not in PLUGINS]
    if unknown:
        raise ToolError(f"Unknown board(s) {', '.join(unknown)}. Call list_job_boards for the ids.")
    off = [b for b in boards if b not in ctx.services.boards.enabled()]
    if off:
        raise ToolError(f"{', '.join(off)} isn't connected. An HR admin connects job boards in Settings → Job boards.")
    return list(dict.fromkeys(boards))


RoleTemplateId = Field(description="A role template id from list_role_templates, e.g. fashion_consultant")


def _template(ctx: ToolContext, template_id: str) -> dict[str, Any]:
    t = ctx.services.role_templates.active(template_id)
    if t is None:
        ids = ", ".join(x.id for x in ctx.services.role_templates.list())
        raise ToolError(f"No role template '{template_id}' in the JD library. Available: {ids}. "
                        "A new role must be added in the console under JDs first.")
    return t.model_dump()
Language = Literal["English", "Hindi", "Kannada", "Tamil", "Telugu", "Marathi", "Gujarati"]


def _vendor_fallback(e: VendorActionUnsupported) -> dict[str, Any]:
    return {"status": "needs_manual_step", "message": str(e), "deep_link": e.deep_link}


# ---------- stores and job ads ----------

class ListRoleTemplates(BaseModel):
    role_family: Literal["store", "warehouse", "corporate"] | None = None


async def list_role_templates(a: ListRoleTemplates, ctx: ToolContext) -> Any:
    return [{"id": t.id, "title": t.title, "role_family": t.role_family, "employment_type": t.employment_type,
             "default_pay_band": t.default_pay_band or None,
             "pay_needs_confirming": not t.default_pay_band or t.default_pay_band.lower().startswith("sample")}
            for t in ctx.services.role_templates.list() if not a.role_family or t.role_family == a.role_family]


class ListStores(BaseModel):
    city: str | None = None
    brand: str | None = None


async def list_stores(a: ListStores, ctx: ToolContext) -> Any:
    return [s for s in ctx.services.stores
            if (not a.city or s["city"].lower() == a.city.lower()) and (not a.brand or s["brand"].lower() == a.brand.lower())]


class DraftJobAd(BaseModel):
    role_template: str = RoleTemplateId
    store_ids: list[str] = Field(min_length=1, description="One job is created per store")
    boards: list[str] | None = Field(None, description="Board ids from list_job_boards; default: every board switched on")
    pay_band: str | None = Field(None, description="Only a pay band HR has published; omit to use the role default")
    experience_min: int | None = Field(None, ge=0, le=30, description="Years; default from the template")
    experience_max: int | None = Field(None, ge=0, le=40, description="Years; default from the template")
    extra_key_skills: list[str] = Field(default_factory=list, description="Added to the template's key skills")
    vacancies: int = Field(1, ge=1, le=200, description="Openings per store")
    extra_notes: str | None = Field(None, description="Anything the recruiter asked to add to the ad")
    extra_requirements: list[str] = Field(default_factory=list, description="Added to the requirements list, e.g. 'Speaks Kannada', 'Available for evening shifts'")
    summary_languages: list[Language] = Field(default_factory=lambda: ["English"])


NAUKRI_GROUP = {"naukri", "iimjobs", "hirist"}
NAUKRI_ONLY_FIELDS = ("functional_area", "naukri_role")


def board_status(ctx: ToolContext, boards: list[str]) -> dict[str, Any]:
    """Plain facts about where jobs can go, so nobody has to guess why a job isn't on a board."""
    from app.boards.catalog import PLUGINS
    connected = set(ctx.services.boards.connected())
    off = [PLUGINS[b].name for b in PLUGINS if b not in connected]
    return {"posting_to": [PLUGINS[b].name if b in PLUGINS else b for b in boards],
            "not_connected": off,
            "note": ("Boards in not_connected aren't set up, so nothing goes to them. That is the only reason a job isn't on "
                     "them; an HR admin connects them in Settings → Job boards." if off else "")}


def draft_view(draft: dict[str, Any]) -> dict[str, Any]:
    """The draft as agents see it: Naukri-only fields appear only when a Naukri-group board is a target."""
    if NAUKRI_GROUP & set(draft.get("boards", [])):
        return draft
    return {k: v for k, v in draft.items() if k not in NAUKRI_ONLY_FIELDS}


async def draft_job_ad(a: DraftJobAd, ctx: ToolContext) -> Any:
    check_text(a.extra_notes, "job ad notes")
    check_text(" ".join(a.extra_requirements + a.extra_key_skills), "job ad requirements")
    tpl = _template(ctx, a.role_template)
    boards = check_boards(a.boards, ctx) if a.boards else ctx.services.boards.default_boards()
    drafts = []
    for store_id in a.store_ids:
        store = ctx.services.store(store_id)
        if not store:
            raise ToolError(f"Unknown store {store_id}. Call list_stores to get valid ids.")
        draft = {
            "draft_id": f"jd_{uuid.uuid4().hex[:8]}",
            "role_template": a.role_template,
            "title": f"{tpl['title']} - {store['brand']}, {store['area']}",
            "summary": tpl["summary"] + (f" {a.extra_notes}" if a.extra_notes else ""),
            "responsibilities": tpl["responsibilities"],
            "requirements": [*tpl["requirements"], *a.extra_requirements],
            "location": f"{store['area']}, {store['city']}",
            "store_id": store_id,
            "employment_type": tpl["employment_type"],
            "experience_min": tpl["experience_min"] if a.experience_min is None else a.experience_min,
            "experience_max": tpl["experience_max"] if a.experience_max is None else a.experience_max,
            "key_skills": [*tpl["key_skills"], *[k for k in a.extra_key_skills if k not in tpl["key_skills"]]],
            "industry": tpl["industry"], "functional_area": tpl["functional_area"], "naukri_role": tpl["naukri_role"],
            "work_mode": tpl["work_mode"], "education": tpl["education"],
            "vacancies": a.vacancies, "show_salary": True,
            "pay_band": a.pay_band or tpl["default_pay_band"],
            "created_by": ctx.actor.id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "screener_questions": ["Which shifts can you work?", "How far do you live from the store?"],
            "boards": boards,
            "summary_languages": a.summary_languages,
        }
        check_draft(draft, ctx)
        ctx.services.job_drafts[draft["draft_id"]] = draft
        drafts.append(draft)
    return {"drafts": [draft_view(d) for d in drafts], "boards": board_status(ctx, drafts[0]["boards"] if drafts else []),
            "next_step": "Show the drafts to the recruiter. Next: create_jobs with these draft ids (one approval covers all)."}


def _empty(v: Any) -> bool:
    return v is None or v == "" or v == []


def check_draft(draft: dict[str, Any], ctx: ToolContext) -> None:
    from app.boards.fields import SOURCES
    salary = annual_range(draft.get("pay_band"))
    draft["salary_min_annual"], draft["salary_max_annual"] = salary if salary else (None, None)
    missing = {}
    for b in draft["boards"]:
        try:
            m = ctx.services.boards.missing(b, draft)
        except KeyError:
            continue
        if m:
            missing[b] = [SOURCES.get(x, x) for x in m]
    draft["missing_fields"] = missing
    pay = str(draft.get("pay_band") or "").strip()
    draft["warnings"] = (["No pay band yet; get the real one before posting"] if not pay else
                         ["Pay band is a placeholder; get the real one before posting"] if pay.lower().startswith("sample") else [])
    naukri_group = [b for b in draft["boards"] if b in NAUKRI_GROUP]
    draft["board_notes"] = ([f"{', '.join(naukri_group)}: functional area and role aren't set; match them to Naukri's lists for better reach"]
                            if naukri_group and (not draft.get("functional_area") or not draft.get("naukri_role")) else [])


class UpdateJobDraft(BaseModel):
    draft_ids: list[str] = Field(min_length=1, max_length=20)
    key_skills: list[str] | None = Field(None, description="Replaces the key skills")
    experience_min: int | None = Field(None, ge=0, le=30)
    experience_max: int | None = Field(None, ge=0, le=40)
    vacancies: int | None = Field(None, ge=1, le=200)
    pay_band: str | None = Field(None, description="Pay band the recruiter gave, e.g. ₹18,000-22,000 per month")
    add_requirements: list[str] = Field(default_factory=list)
    remove_requirements: list[str] = Field(default_factory=list, description="Exact requirement lines to remove")
    extra_notes: str | None = Field(None, description="Replaces the sentence added to the summary")


async def update_job_draft(a: UpdateJobDraft, ctx: ToolContext) -> Any:
    check_text(" ".join([*a.add_requirements, *(a.key_skills or []), a.extra_notes or "", a.pay_band or ""]), "job ad changes")
    updated = []
    for draft_id in a.draft_ids:
        d = ctx.services.job_drafts.get(draft_id)
        if not d:
            raise ToolError(f"No job draft {draft_id}")
        if a.pay_band:
            d["pay_band"] = a.pay_band
        for k in ("key_skills", "experience_min", "experience_max", "vacancies"):
            if getattr(a, k) is not None:
                d[k] = getattr(a, k)
        d["requirements"] = [r for r in d["requirements"] if r not in a.remove_requirements] + [r for r in a.add_requirements if r not in d["requirements"]]
        if a.extra_notes is not None:
            base = (ctx.services.role_templates.get(d["role_template"]) or {}).get("summary", d["summary"])
            d["summary"] = base + (f" {a.extra_notes}" if a.extra_notes else "")
        check_draft(d, ctx)
        updated.append(d)
    return {"drafts": [draft_view(d) if isinstance(d, dict) else d for d in updated]}


class CreateJobs(BaseModel):
    draft_ids: list[str] = Field(min_length=1, max_length=20)


async def create_jobs(a: CreateJobs, ctx: ToolContext) -> Any:
    jobs = []
    for draft_id in a.draft_ids:
        draft = ctx.services.job_drafts.get(draft_id)
        if not draft:
            raise ToolError(f"No job draft {draft_id}")
        if draft.get("warnings"):
            raise ToolError(f"Draft {draft_id} isn't ready: {'; '.join(draft['warnings'])}. Fix it with update_job_draft first.")
        try:
            created = await ctx.services.hiring.create_job(draft)
            draft["hr_job_id"] = created.get("job_id")  # locks the draft: edits now happen in the hiring system
            draft["hr_system"], draft["hr_system_name"] = ctx.services.hiring_id, ctx.services.hiring_name
            jobs.append({"draft_id": draft_id, **created})
        except VendorActionUnsupported as e:
            jobs.append({"draft_id": draft_id, **_vendor_fallback(e)})
    return {"jobs": jobs}


class PublishJobs(BaseModel):
    job_ids: list[str] = Field(min_length=1, max_length=20)
    boards: list[str] = Field(min_length=1, description="Board ids from list_job_boards")


def draft_for_job(ctx: ToolContext, job_id: str) -> dict[str, Any] | None:
    return next((d for d in ctx.services.job_drafts.values() if d.get("hr_job_id") == job_id), None)


def _mark(draft: dict[str, Any] | None, board: str, status: str, **extra: Any) -> None:
    if draft is not None:
        draft.setdefault("postings", {})[board] = {"status": status, "at": datetime.now(timezone.utc).isoformat(), **extra}


async def publish_jobs(a: PublishJobs, ctx: ToolContext) -> Any:
    from app.boards.catalog import PLUGINS
    from app.integrations.common import safe_error
    boards = check_boards(a.boards, ctx)
    company = ctx.services.boards.company()
    jobs = []
    for job_id in a.job_ids:
        draft = draft_for_job(ctx, job_id)
        result: dict[str, Any] = {"job_id": job_id, "live_on": [], "notes": []}
        if draft is None:
            result["notes"].append(f"Couldn't find the job ad for {job_id}; nothing was posted")
            jobs.append(result)
            continue
        for b in boards:
            name = PLUGINS[b].name
            if b == "careers_page":
                result["live_on"].append(b)
                _mark(draft, b, "live")
                continue
            missing = ctx.services.boards.missing(b, draft)
            if missing:
                from app.boards.fields import SOURCES
                result["notes"].append(f"{name}: not sent, missing {', '.join(SOURCES.get(m, m).lower() for m in missing)}")
                _mark(draft, b, "not_sent", reason=f"missing {', '.join(missing)}")
                continue
            try:
                posted = await ctx.services.boards.plugin(b).publish(draft, company)
            except Exception as e:  # the portal's error, minus anything sensitive
                result["notes"].append(f"{name} didn't accept it: {safe_error(e, name)}")
                _mark(draft, b, "failed", reason=safe_error(e, name))
                continue
            result["live_on"].append(b)
            _mark(draft, b, "live", board_job_id=posted["board_job_id"], url=posted.get("url"))
        result["live_on"] = sorted(set(result["live_on"]))
        if not result["notes"]:
            result.pop("notes")
        jobs.append(result)
    return {"jobs": jobs, "boards": board_status(ctx, boards)}


class CloseJob(BaseModel):
    job_id: str


async def close_job(a: CloseJob, ctx: ToolContext) -> Any:
    from app.integrations.common import safe_error
    draft = draft_for_job(ctx, a.job_id)
    taken_down, problems = [], []
    for b, p in ((draft or {}).get("postings") or {}).items():
        if p["status"] != "live":
            continue
        plugin = ctx.services.boards.plugin(b)
        try:
            if plugin is not None and p.get("board_job_id"):
                await plugin.close(p["board_job_id"])
            p["status"] = "closed"
            taken_down.append(b)
        except Exception as e:
            problems.append(f"{b}: {safe_error(e, b)}")
    try:
        result = await ctx.services.hiring.close_job(a.job_id)
    except VendorActionUnsupported as e:
        result = _vendor_fallback(e)
    result["taken_down_from"] = taken_down
    if problems:
        result["could_not_take_down"] = problems
    return result


class PostingReport(BaseModel):
    status: Literal["open", "closed", "all"] = "open"


async def posting_report(a: PostingReport, ctx: ToolContext) -> Any:
    jobs = await ctx.services.hiring.list_jobs()
    out = []
    for j in jobs:
        if a.status != "all" and j.get("status") != a.status:
            continue
        postings = (draft_for_job(ctx, j["id"]) or {}).get("postings") or {}
        out.append({"job_id": j["id"], "title": j.get("title"), "status": j.get("status"),
                    "live_on": sorted(b for b, p in postings.items() if p["status"] == "live"),
                    "not_posted": {b: p.get("reason", p["status"]) for b, p in postings.items() if p["status"] in {"not_sent", "failed"}},
                    "applies_by_board": j.get("applies", {})})
    return out


class ListJobBoards(BaseModel):
    include_off: bool = False


async def list_job_boards(a: ListJobBoards, ctx: ToolContext) -> Any:
    return [{"id": b["id"], "name": b["name"], "audience": b["audience"], "connected": b["connected"], "used_by_default": b["default"]}
            for b in ctx.services.boards.view()["boards"] if a.include_off or b["connected"]]


# ---------- candidate search ----------

class SearchTalentPool(BaseModel):
    filters: TalentFilters
    query: str = Field("", description="Free-text description of the experience wanted")
    limit: int = Field(20, ge=1, le=50)


async def search_talent_pool(a: SearchTalentPool, ctx: ToolContext) -> Any:
    check_text(a.query, "search")
    results = ctx.services.talent_pool.search(a.filters, a.query, a.limit)
    return {"count": len(results), "results": results,
            "note": "Sorted by distance, then most recently active. Not a ranking of suitability."}


class SearchResdex(BaseModel):
    filters: TalentFilters
    keywords: list[str] = Field(default_factory=list)


async def search_resdex(a: SearchResdex, ctx: ToolContext) -> Any:
    check_text(" ".join(a.keywords), "search")
    if ctx.services.resdex is None:
        raise ToolError("Naukri Resdex API access is not set up yet. Offer the recruiter the filters to run in Resdex themselves.")
    try:
        previews = await ctx.services.resdex.search(a.filters.model_dump(), a.keywords)
    except ConnectorNotConfigured as e:
        raise ToolError(str(e)) from e
    return {"count": len(previews), "previews": previews, "downloads_left_today": ctx.services.resdex.quota_left(),
            "note": "Previews only. Downloading a profile uses the licence quota and needs approval (download_resdex_profile)."}


class DownloadResdexProfile(BaseModel):
    profile_id: str
    job_id: str = Field(description="Job id in the hiring system to add the candidate to")


async def download_resdex_profile(a: DownloadResdexProfile, ctx: ToolContext) -> Any:
    if ctx.services.resdex is None:
        raise ToolError("Naukri Resdex API access is not set up yet")
    profile = await ctx.services.resdex.download_profile(a.profile_id)
    ctx.services.downloaded_profiles[profile["id"]] = profile  # contact details now licensed for this hire
    added = await ctx.services.hiring.add_candidate(a.job_id, {"id": profile["id"], "name": profile["name"], "phone": profile["phone"]}, "naukri_resdex")
    return {"added_to_hiring_system": added, "downloads_left_today": ctx.services.resdex.quota_left()}


class BuildLinkedInSearch(BaseModel):
    role_template: str = RoleTemplateId
    location: str
    skills: list[str] = Field(default_factory=list)


async def build_linkedin_search(a: BuildLinkedInSearch, ctx: ToolContext) -> Any:
    check_text(" ".join(a.skills), "search")
    t = _template(ctx, a.role_template)
    return build_boolean_search(a.role_template, a.skills, a.location, titles=t["search_titles"] or [t["title"]])


# ---------- pipeline and outreach ----------

class AddToJob(BaseModel):
    candidate_ids: list[str] = Field(min_length=1, max_length=50)
    job_id: str


async def add_to_job(a: AddToJob, ctx: ToolContext) -> Any:
    added = []
    for cid in a.candidate_ids:
        c = ctx.services.talent_pool.get(cid)
        if not c:
            raise ToolError(f"No candidate {cid} in the talent pool")
        added.append(await ctx.services.hiring.add_candidate(a.job_id, c, c["source"]))
    return {"added": added}


class DraftOutreach(BaseModel):
    candidate_ids: list[str] = Field(min_length=1, max_length=50)
    job_id: str | None = Field(None, description="Job id in the hiring system, if it exists yet")
    role: str = Field(description="Role and store the invite is about, e.g. Fashion Consultant at Saffron Street Koramangala")
    language: Language = "English"
    channel: Literal["whatsapp", "email"] = "whatsapp"
    message: str = Field(description="The invitation text. Say where their details came from and how to opt out.")


async def draft_outreach(a: DraftOutreach, ctx: ToolContext) -> Any:
    check_text(a.message, "message")
    draft_id = f"out_{uuid.uuid4().hex[:8]}"
    ctx.services.outreach_drafts[draft_id] = a.model_dump()
    return {"draft_id": draft_id, "recipients": len(a.candidate_ids),
            "next_step": "Show the message to the recruiter; call send_outreach with this draft_id once they are happy."}


class SendOutreach(BaseModel):
    draft_id: str


async def send_outreach(a: SendOutreach, ctx: ToolContext) -> Any:
    draft = ctx.services.outreach_drafts.get(a.draft_id)
    if not draft:
        raise ToolError(f"No outreach draft {a.draft_id}")
    # The candidate assistant owns WhatsApp: templates, opt-outs, replies and booking.
    for cid in draft["candidate_ids"]:
        ctx.services.outbox.append({"candidate_id": cid, "job_id": draft["job_id"], "role": draft["role"], "channel": draft["channel"],
                                    "language": draft["language"], "message": draft["message"]})
    await ctx.emit("outbox", agent="candidate_assistant", count=len(draft["candidate_ids"]), role=draft["role"])
    return {"queued": len(draft["candidate_ids"]), "handled_by": "candidate assistant"}


class GetApprovalStatus(BaseModel):
    approval_id: str


async def get_approval_status(a: GetApprovalStatus, ctx: ToolContext) -> Any:
    act = ctx.approvals.get(a.approval_id)
    return {"approval_id": act.id, "tool": act.tool_name, "status": act.status.value, "result": act.result, "error": act.error, "note": act.note}


# ---------- what an approver sees ----------

def _preview_create(a: CreateJobs, ctx: ToolContext) -> str:
    drafts = [ctx.services.job_drafts.get(d) for d in a.draft_ids]
    lines = [f"{d['title']} · {d['pay_band']}" for d in drafts if d]
    return "\n".join(lines) or "Unknown drafts"


def _preview_publish(a: PublishJobs, ctx: ToolContext) -> str:
    from app.boards.catalog import PLUGINS
    titles = [(draft_for_job(ctx, j) or {}).get("title", j) for j in a.job_ids]
    on = set(ctx.services.boards.enabled())
    names = [PLUGINS[b].name + ("" if b in on else " (not connected)") for b in a.boards if b in PLUGINS]
    return f"Post to {', '.join(names)} through their APIs. Uses job-board credits.\n" + "\n".join(titles)


def _preview_send(a: SendOutreach, ctx: ToolContext) -> str:
    d = ctx.services.outreach_drafts.get(a.draft_id)
    if not d:
        return "Unknown draft"
    names = [(ctx.services.talent_pool.get(c) or {}).get("name", c) for c in d["candidate_ids"]]
    return f"To {', '.join(names)} on {d['channel']} ({d['language']}):\n\"{d['message']}\""


def build_registry() -> ToolRegistry:
    from app.hr_agent.lifecycle_tools import lifecycle_tools
    R = Role
    return ToolRegistry([
        Tool("list_role_templates", "List the role templates in the JD library (ids, titles, default pay). Every job ad starts from one.", ListRoleTemplates, list_role_templates),
        Tool("list_stores", "List the company's stores with ids, brand and area. Use before drafting ads.", ListStores, list_stores),
        Tool("draft_job_ad", "Draft one job ad per store from a role template and check each board's required fields. Drafts only; nothing is posted.", DraftJobAd, draft_job_ad, min_role=R.recruiter),
        Tool("update_job_draft", "Change drafts before they are posted: pay band, requirements, the summary note. Drafts only; nothing is posted.", UpdateJobDraft, update_job_draft, min_role=R.recruiter),
        Tool("create_jobs", "Create jobs in the hiring system (Keka, greytHR, Workday or whichever is connected) from job-ad drafts, one per draft. One approval covers the batch.", CreateJobs, create_jobs,
             needs_approval=True, approver_role=R.recruiter, min_role=R.recruiter, summarize=lambda a: f"Create {len(a.draft_ids)} job(s) in the hiring system", preview=_preview_create),
        Tool("publish_jobs", "Post jobs to connected job boards (see list_job_boards) through each board's API. Spends board credits; needs an HR admin's approval.", PublishJobs, publish_jobs,
             needs_approval=True, approver_role=R.hr_admin, min_role=R.recruiter, summarize=lambda a: f"Publish {len(a.job_ids)} job(s) to {', '.join(a.boards)}", preview=_preview_publish),
        Tool("close_job", "Take a job down from every job board it's on and close it in the hiring system. Needs approval.", CloseJob, close_job,
             needs_approval=True, approver_role=R.recruiter, min_role=R.recruiter, summarize=lambda a: f"Close job {a.job_id}"),
        Tool("posting_report", "Jobs with the boards they are live on, boards they couldn't be posted to and why, and applies per board.", PostingReport, posting_report),
        Tool("list_job_boards", "Job boards connected through their APIs, who each suits, and which are used for new jobs by default.", ListJobBoards, list_job_boards),
        Tool("search_talent_pool", "Search the company's own consented candidates (past applicants and chat leads). Free.", SearchTalentPool, search_talent_pool),
        Tool("search_resdex", "Search Naukri Resdex. Returns previews without contact details; free within the licence.", SearchResdex, search_resdex, min_role=R.recruiter),
        Tool("download_resdex_profile", "Download a Resdex profile into a job in the hiring system. Uses licence quota; needs approval.", DownloadResdexProfile, download_resdex_profile,
             needs_approval=True, approver_role=R.recruiter, min_role=R.recruiter, summarize=lambda a: f"Download Resdex profile {a.profile_id} into {a.job_id}"),
        Tool("build_linkedin_search", "Write a LinkedIn Recruiter search for the recruiter to run. The agent cannot search LinkedIn itself.", BuildLinkedInSearch, build_linkedin_search, min_role=R.recruiter),
        Tool("add_to_job", "Add talent-pool candidates to a job in the hiring system. Needs approval.", AddToJob, add_to_job,
             needs_approval=True, approver_role=R.recruiter, summarize=lambda a: f"Add {len(a.candidate_ids)} candidate(s) to {a.job_id}"),
        Tool("draft_outreach", "Draft an invitation to apply or book a slot. Drafts only; nothing is sent.", DraftOutreach, draft_outreach),
        Tool("send_outreach", "Send an approved outreach draft through the candidate assistant. Needs approval.", SendOutreach, send_outreach,
             needs_approval=True, approver_role=R.recruiter, summarize=lambda a: f"Send WhatsApp invites ({a.draft_id})", preview=_preview_send),
        Tool("get_approval_status", "Check whether a pending action was approved, rejected or failed, and its result.", GetApprovalStatus, get_approval_status),
        *lifecycle_tools(),
    ])
