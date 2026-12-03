"""Tools for the later hiring stages: the candidate pipeline, reviewing, email outreach, replies and interviews.

People stay in charge: only recruiters shortlist or drop candidates (in the Pipeline tab), every email and every
calendar change waits for approval, and reviews hold evidence against the job's requirements, never a score.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.guards.fairness import check_text
from app.messaging.calendar import IST
from app.pipeline.store import STAGE_LABEL
from app.tools.registry import Tool, ToolContext, ToolError
from app.tools.roles import Role


# ---------- helpers ----------

def _draft(ctx: ToolContext, draft_id: str) -> dict[str, Any]:
    d = ctx.services.job_drafts.get(draft_id)
    if d is None:
        raise ToolError(f"No job ad {draft_id}")
    return d


def _pipe(ctx: ToolContext):
    return ctx.services.pipeline


def _mail(ctx: ToolContext):
    if ctx.services.mail is None:
        raise ToolError("No email account is connected. An HR admin connects one in Settings → Email.")
    return ctx.services.mail


def _calendar(ctx: ToolContext):
    if ctx.services.calendar is None:
        raise ToolError("No calendar is connected. An HR admin connects one in Settings → Calendar.")
    return ctx.services.calendar


def _signoff(ctx: ToolContext) -> str:
    """Emails sign off with the company name from Settings → Job boards → Company profile."""
    boards = ctx.services.boards
    name = (boards.company().get("name") or "").strip() if boards is not None else ""
    return f"{name} hiring team" if name else "The hiring team"

def _first_name(name: str) -> str:
    return (name or "there").split()[0].rstrip(".")


def _person(ctx: ToolContext, candidate_id: str) -> dict[str, Any]:
    c = ctx.services.talent_pool.get(candidate_id)
    if c:
        profile = (f"{c['experience_years']:g} years: {c['experience']}. Lives in {c['area']}. Speaks {', '.join(c['languages'])}. "
                   f"Available {', '.join(c['shifts'])} shifts.")
        return {"id": c["id"], "name": c["name"], "email": c.get("email"), "phone": c.get("phone"), "profile": profile, "source": c["source"]}
    p = ctx.services.downloaded_profiles.get(candidate_id)
    if p:
        profile = f"{p['headline']}. Lives in {p['area']}. Speaks {', '.join(p['languages'])}."
        return {"id": p["id"], "name": p["name"], "email": p.get("email"), "phone": p.get("phone"), "profile": profile, "source": "naukri_resdex"}
    raise ToolError(f"{candidate_id} isn't in the talent pool or a downloaded Resdex profile. Download Resdex profiles first.")


def _when(dt: datetime) -> str:
    return dt.astimezone(IST).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def _parse_slot(s: str) -> datetime:
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ToolError(f"{s} isn't a valid time; use ISO format like 2026-12-05T11:00:00+05:30") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=IST)


def _interviewer(ctx: ToolContext, draft: dict[str, Any]) -> dict[str, Any]:
    cfg = ctx.services.scheduling.data
    for i in cfg["interviewers"]:
        if draft["store_id"] in i.get("store_ids", []):
            return i
    raise ToolError(f"No interviewer is set for {draft['location']}. An HR admin adds one in Settings → Calendar.")


# ---------- pipeline ----------

class AddToPipeline(BaseModel):
    draft_id: str = Field(description="The job ad (jd_…) these candidates are for")
    candidate_ids: list[str] = Field(min_length=1, max_length=50)


async def add_to_pipeline(a: AddToPipeline, ctx: ToolContext) -> Any:
    _draft(ctx, a.draft_id)
    added, already = [], []
    for cid in a.candidate_ids:
        person = _person(ctx, cid)
        _, new = _pipe(ctx).add(a.draft_id, person, person["source"], by=ctx.agent)
        (added if new else already).append(cid)
    return {"added": added, "already_in_pipeline": already}


class PipelineOverview(BaseModel):
    pass


async def pipeline_overview(a: PipelineOverview, ctx: ToolContext) -> Any:
    jobs = []
    for ref, d in ctx.services.job_drafts.items():
        counts = {k: v for k, v in _pipe(ctx).counts(ref).items() if v}
        if counts:
            jobs.append({"draft_id": ref, "title": d["title"], "counts": counts})
    return {"jobs": jobs, "note": "" if jobs else "No candidates in any pipeline yet."}


class ListPipeline(BaseModel):
    draft_id: str
    stage: str | None = Field(None, description="Only this stage, e.g. shortlisted, interested")


async def list_pipeline(a: ListPipeline, ctx: ToolContext) -> Any:
    d = _draft(ctx, a.draft_id)
    cands = _pipe(ctx).candidates(a.draft_id, a.stage)
    placeholder = any("pay" in w.lower() for w in d.get("warnings", []))
    job = {"title": d["title"], "location": d["location"], "pay": None if placeholder else d.get("pay_band")}

    def row(c: dict[str, Any]) -> dict[str, Any]:
        r = {"candidate_id": c["candidate_id"], "name": c["name"], "stage": c["stage"], "has_email": bool(c.get("email")),
             "reviewed": bool(c["review"]), "chosen_slot": c.get("chosen_slot"), "interview": c["interview"]}
        if c.get("offered_slots"):
            r["offered_slots"] = c["offered_slots"]
        last_in = next((m for m in reversed(c.get("messages", [])) if m["direction"] == "in"), None)
        if last_in:
            r["last_reply"] = last_in["body"][:500]
        return r

    return {"job": job, "counts": {STAGE_LABEL[k]: v for k, v in _pipe(ctx).counts(a.draft_id).items() if v},
            "candidates": [row(c) for c in cands]}


# ---------- reviewing ----------

class GetReviewMaterial(BaseModel):
    draft_id: str
    candidate_id: str


async def get_review_material(a: GetReviewMaterial, ctx: ToolContext) -> Any:
    d, c = _draft(ctx, a.draft_id), _pipe(ctx).get(a.draft_id, a.candidate_id)
    return {"job": {"title": d["title"], "requirements": d["requirements"], "key_skills": d.get("key_skills", []),
                    "experience_years": f"{d.get('experience_min', 0)}-{d.get('experience_max', 0)}", "location": d["location"]},
            "candidate": {"candidate_id": c["candidate_id"], "name": c["name"], "profile": c["profile"]}}


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement: str = Field(max_length=200)
    status: Literal["shown", "partly", "not_shown"]
    evidence: str = Field("", max_length=300, description="What in the profile shows it; empty if not shown")


class SaveReview(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no score, rank or verdict fields
    draft_id: str
    candidate_id: str
    evidence: list[Evidence] = Field(min_length=1, max_length=20)
    questions_to_ask: list[str] = Field(default_factory=list, max_length=6, description="Things to check with the candidate")


async def save_review(a: SaveReview, ctx: ToolContext) -> Any:
    check_text(" ".join([e.requirement + " " + e.evidence for e in a.evidence] + a.questions_to_ask), "review")
    c = _pipe(ctx).get(a.draft_id, a.candidate_id)
    c["review"] = {"evidence": [e.model_dump() for e in a.evidence], "questions_to_ask": a.questions_to_ask,
                   "by": ctx.agent, "at": datetime.now(timezone.utc).isoformat()}
    if c["stage"] == "sourced":
        _pipe(ctx).move(a.draft_id, a.candidate_id, "reviewed", by=ctx.agent)
    _pipe(ctx).save()
    shown = sum(e.status == "shown" for e in a.evidence)
    return {"saved": True, "summary": f"{shown} of {len(a.evidence)} requirements shown in the profile",
            "next": "A recruiter shortlists in the Pipeline tab; the agents never shortlist."}


# ---------- email outreach ----------

class DraftEmail(BaseModel):
    draft_id: str
    candidate_ids: list[str] = Field(min_length=1, max_length=50)
    subject: str = Field(max_length=150)
    body: str = Field(max_length=3000, description="Use {first_name} for the candidate's first name. Say how their details "
                                                    "were found and how to opt out.")


async def draft_email(a: DraftEmail, ctx: ToolContext) -> Any:
    check_text(a.subject + " " + a.body, "email")
    d = _draft(ctx, a.draft_id)
    not_ok = []
    for cid in a.candidate_ids:
        c = _pipe(ctx).get(a.draft_id, cid)
        if c["stage"] != "shortlisted":
            not_ok.append(f"{c['name']} ({STAGE_LABEL[c['stage']].lower()})")
        elif not c.get("email"):
            not_ok.append(f"{c['name']} (no email address)")
    if not_ok:
        raise ToolError("Only shortlisted candidates with an email address can be emailed. Not ready: " + ", ".join(not_ok))
    eid = f"em_{uuid.uuid4().hex[:8]}"
    ctx.services.email_drafts[eid] = {"draft_id": a.draft_id, "job": d["title"], "candidate_ids": a.candidate_ids,
                                      "subject": a.subject, "body": a.body}
    return {"email_draft_id": eid, "recipients": len(a.candidate_ids), "next": "send_emails needs a recruiter's approval"}


class SendEmails(BaseModel):
    email_draft_id: str


async def send_emails(a: SendEmails, ctx: ToolContext) -> Any:
    e = ctx.services.email_drafts.get(a.email_draft_id)
    if e is None:
        raise ToolError(f"No email draft {a.email_draft_id}")
    mail, sent = _mail(ctx), []
    for cid in e["candidate_ids"]:
        c = _pipe(ctx).get(e["draft_id"], cid)
        body = e["body"].replace("{first_name}", _first_name(c["name"]))
        mid = await mail.send(c["email"], e["subject"], body)
        _pipe(ctx).log_message(e["draft_id"], cid, "out", "email", e["subject"], body, mid, by=ctx.actor.id)
        _pipe(ctx).move(e["draft_id"], cid, "contacted", by=ctx.agent, note="emailed")
        sent.append(c["name"])
    return {"sent_to": sent, "from": ctx.services.mail_name}


def _preview_send_emails(a: SendEmails, ctx: ToolContext) -> str:
    e = ctx.services.email_drafts.get(a.email_draft_id)
    if not e:
        return "Unknown draft"
    names = [_pipe(ctx).get(e["draft_id"], c)["name"] for c in e["candidate_ids"]]
    return f"To {', '.join(names)} from {ctx.services.mail_name}\nSubject: {e['subject']}\n\n{e['body']}"


# ---------- inbox ----------

class CheckInbox(BaseModel):
    pass


async def check_inbox(a: CheckInbox, ctx: ToolContext) -> Any:
    mail, pipe = _mail(ctx), _pipe(ctx)
    msgs, cursor = await mail.fetch_new(pipe.data.get("inbox_cursor"))
    pipe.data["inbox_cursor"] = cursor
    matched, unmatched = [], 0
    for m in msgs:
        hits = pipe.find_by_email(m["from"])
        if not hits:
            unmatched += 1
            continue
        ref, c = hits[-1]
        pipe.log_message(ref, c["candidate_id"], "in", "email", m["subject"], m["body"], m["id"])
        matched.append({"draft_id": ref, "candidate_id": c["candidate_id"], "name": c["name"], "stage": c["stage"],
                        "subject": m["subject"], "reply": m["body"][:1000],
                        "offered_slots": [_when(_parse_slot(x)) + f" = {x}" for x in c.get("offered_slots", [])]})
    pipe.save()
    return {"new_replies": matched, "other_new_emails": unmatched,
            "next": "Record what each reply means with record_reply. Never decide for the recruiter."}


class RecordReply(BaseModel):
    draft_id: str
    candidate_id: str
    intent: Literal["interested", "declined", "question", "chose_slot", "other"]
    summary: str = Field(max_length=300)
    chosen_slot: str | None = Field(None, description="ISO time of the slot they picked, for chose_slot")


async def record_reply(a: RecordReply, ctx: ToolContext) -> Any:
    check_text(a.summary, "reply summary")
    pipe = _pipe(ctx)
    c = pipe.get(a.draft_id, a.candidate_id)
    if a.intent in {"interested", "declined", "question"}:
        pipe.move(a.draft_id, a.candidate_id, a.intent, by=ctx.agent, note=a.summary)
    else:
        c["history"].append({"at": datetime.now(timezone.utc).isoformat(), "stage": c["stage"], "by": ctx.agent, "note": a.summary})
    if a.intent == "chose_slot":
        if not a.chosen_slot or a.chosen_slot not in c.get("offered_slots", []):
            raise ToolError("chosen_slot must be one of the slots offered to this candidate")
        c["chosen_slot"] = a.chosen_slot
    pipe.save()
    return {"recorded": a.intent, "stage": pipe.get(a.draft_id, a.candidate_id)["stage"]}


class DraftReply(BaseModel):
    draft_id: str
    candidate_id: str
    body: str = Field(max_length=3000)
    follow_up: bool = Field(False, description="True only when the recruiter gave new facts to send after an earlier reply")


async def draft_reply(a: DraftReply, ctx: ToolContext) -> Any:
    check_text(a.body, "reply")
    c = _pipe(ctx).get(a.draft_id, a.candidate_id)
    last_in = next((m for m in reversed(c["messages"]) if m["direction"] == "in"), None)
    if c["messages"] and c["messages"][-1]["direction"] == "out" and last_in and not a.follow_up:
        raise ToolError(f"{c['name']}'s latest email has already been answered. Wait for a new reply, or set follow_up "
                        "only if the recruiter gave you new facts to send.")
    rid = f"re_{uuid.uuid4().hex[:8]}"
    ctx.services.email_drafts[rid] = {"draft_id": a.draft_id, "candidate_id": a.candidate_id, "body": a.body,
                                      "subject": "Re: " + (last_in["subject"].removeprefix("Re: ") if last_in else "Your application"),
                                      "in_reply_to": last_in["message_id"] if last_in else None}
    return {"reply_draft_id": rid, "next": "send_reply needs a recruiter's approval"}


class SendReply(BaseModel):
    reply_draft_id: str


async def send_reply(a: SendReply, ctx: ToolContext) -> Any:
    r = ctx.services.email_drafts.get(a.reply_draft_id)
    if r is None:
        raise ToolError(f"No reply draft {a.reply_draft_id}")
    c = _pipe(ctx).get(r["draft_id"], r["candidate_id"])
    mid = await _mail(ctx).send(c["email"], r["subject"], r["body"], r["in_reply_to"])
    _pipe(ctx).log_message(r["draft_id"], r["candidate_id"], "out", "email", r["subject"], r["body"], mid, by=ctx.actor.id)
    return {"sent_to": c["name"]}


def _preview_send_reply(a: SendReply, ctx: ToolContext) -> str:
    r = ctx.services.email_drafts.get(a.reply_draft_id)
    if not r:
        return "Unknown draft"
    c = _pipe(ctx).get(r["draft_id"], r["candidate_id"])
    last_in = next((m for m in reversed(c["messages"]) if m["direction"] == "in"), None)
    return (f"To {c['name']}\nThey wrote: \"{last_in['body'][:200]}\"\n\n" if last_in else f"To {c['name']}\n\n") + f"Reply:\n{r['body']}"


# ---------- interviews ----------

class FindSlots(BaseModel):
    draft_id: str
    days_ahead: int = Field(5, ge=1, le=21)
    count: int = Field(3, ge=1, le=24, description="How many slots; ask for 3 per candidate when offering several people")
    per_day: int = Field(1, ge=1, le=6, description="Most slots to return from one day")


async def find_slots(a: FindSlots, ctx: ToolContext) -> Any:
    d = _draft(ctx, a.draft_id)
    who, cfg = _interviewer(ctx, d), ctx.services.scheduling.data
    mins = int(cfg["slot_minutes"])
    start_h, start_m = map(int, cfg["day_start"].split(":"))
    end_h, end_m = map(int, cfg["day_end"].split(":"))
    now = datetime.now(IST)
    first_day = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = first_day + timedelta(days=a.days_ahead)
    busy = (await _calendar(ctx).busy([who["email"]], first_day, window_end)).get(who["email"], [])
    # times already offered to someone else or booked stay off the list, so two people never get the same slot
    held = {x: cand["name"] for cand in _pipe(ctx).candidates(a.draft_id) if not cand.get("interview")
            or cand["interview"].get("status") == "cancelled" for x in cand.get("offered_slots", [])}
    taken = set(held)
    slots, day = [], first_day
    while day < window_end and len(slots) < a.count:
        t, today = day.replace(hour=start_h, minute=start_m), 0
        day_end = day.replace(hour=end_h, minute=end_m)
        while t + timedelta(minutes=mins) <= day_end and today < a.per_day and len(slots) < a.count:
            end = t + timedelta(minutes=mins)
            if not any(b0 < end and b1 > t for b0, b1 in busy) and t.isoformat() not in taken:
                slots.append({"start": t.isoformat(), "label": _when(t)})
                today += 1
            t = end
        day += timedelta(days=1)
    return {"interviewer": who["name"], "location": d["location"], "minutes": mins, "slots": slots,
            "held": [{"start": x, "label": _when(_parse_slot(x)), "held_for": n} for x, n in held.items()],
            "note": "Give each candidate different slots. Times in held are reserved for that candidate and left out of "
                    "slots; to book a candidate's chosen_slot, call book_interview with it directly."}


class OfferSlots(BaseModel):
    draft_id: str
    candidate_id: str
    slots: list[str] = Field(min_length=1, max_length=4, description="ISO start times from find_slots")
    message: str = Field("", max_length=1000, description="Optional extra line for the email")


def _slots_email(ctx: ToolContext, a: OfferSlots) -> tuple[str, str]:
    d, c = _draft(ctx, a.draft_id), _pipe(ctx).get(a.draft_id, a.candidate_id)
    role = d["title"].split(" - ")[0]
    lines = "\n".join(f"{i}. {_when(_parse_slot(s))}" for i, s in enumerate(a.slots, 1))
    body = (f"Hi {_first_name(c['name'])},\n\nThanks for your interest in the {role} role at {d['location']}. "
            f"Here are some times for a short interview:\n\n{lines}\n\nReply with the number that suits you."
            + (f"\n\n{a.message}" if a.message else "") + f"\n\n{_signoff(ctx)}")
    return f"Interview times: {role}", body


async def offer_slots(a: OfferSlots, ctx: ToolContext) -> Any:
    c = _pipe(ctx).get(a.draft_id, a.candidate_id)
    others = {x for o in _pipe(ctx).candidates(a.draft_id) if o["candidate_id"] != a.candidate_id for x in o.get("offered_slots", [])}
    clash = [s for s in a.slots if s in others]
    if clash:
        raise ToolError(f"{', '.join(_when(_parse_slot(x)) for x in clash)} already offered to someone else; find_slots again")
    subject, body = _slots_email(ctx, a)
    mid = await _mail(ctx).send(c["email"], subject, body)
    c["offered_slots"] = list(a.slots)
    _pipe(ctx).log_message(a.draft_id, a.candidate_id, "out", "email", subject, body, mid, by=ctx.actor.id)
    _pipe(ctx).move(a.draft_id, a.candidate_id, "slots_offered", by=ctx.agent)
    return {"offered": [_when(_parse_slot(s)) for s in a.slots], "to": c["name"]}


class BookInterview(BaseModel):
    draft_id: str
    candidate_id: str
    start: str = Field(description="ISO start time, normally the slot the candidate chose")


async def book_interview(a: BookInterview, ctx: ToolContext) -> Any:
    d, c = _draft(ctx, a.draft_id), _pipe(ctx).get(a.draft_id, a.candidate_id)
    if c["stage"] in {"declined", "not_proceeding"}:
        raise ToolError(f"{c['name']} is {STAGE_LABEL[c['stage']].lower()}; nothing booked")
    who, mins = _interviewer(ctx, d), int(ctx.services.scheduling.data["slot_minutes"])
    start = _parse_slot(a.start)
    end = start + timedelta(minutes=mins)
    clash = (await _calendar(ctx).busy([who["email"]], start, end)).get(who["email"], [])
    if any(b0 < end and b1 > start for b0, b1 in clash):
        raise ToolError(f"{who['name']} is no longer free at {_when(start)}; find new slots")
    role = d["title"].split(" - ")[0]
    title = f"Interview: {c['name']}, {role}"
    eid = await _calendar(ctx).create_event(who["email"], title, start, end, [c["email"]], d["location"],
                                            f"Interview for {d['title']}. Booked by HireDesk for {ctx.actor.id}.")
    body = (f"Hi {_first_name(c['name'])},\n\nYour interview is confirmed for {_when(start)} at {d['location']}, "
            f"with {who['name']}. It takes about {mins} minutes.\n\nReply to this email if you need to change it.\n\n{_signoff(ctx)}")
    mid = await _mail(ctx).send(c["email"], f"Interview confirmed: {role}", body)
    c["interview"] = {"start": start.isoformat(), "end": end.isoformat(), "interviewer": who["name"], "interviewer_email": who["email"],
                      "event_id": eid, "location": d["location"], "status": "booked"}
    _pipe(ctx).log_message(a.draft_id, a.candidate_id, "out", "email", f"Interview confirmed: {role}", body, mid, by=ctx.actor.id)
    _pipe(ctx).move(a.draft_id, a.candidate_id, "scheduled", by=ctx.agent, note=_when(start))
    return {"booked": _when(start), "with": who["name"], "event_id": eid}


def _preview_book(a: BookInterview, ctx: ToolContext) -> str:
    try:
        d, c = _draft(ctx, a.draft_id), _pipe(ctx).get(a.draft_id, a.candidate_id)
        who = _interviewer(ctx, d)
        return f"{c['name']} with {who['name']} on {_when(_parse_slot(a.start))} at {d['location']}.\nAdds it to {who['name']}'s calendar and emails the candidate."
    except ToolError as e:
        return str(e)


class MoveInterview(BaseModel):
    draft_id: str
    candidate_id: str
    new_start: str | None = Field(None, description="ISO time to move to; omit to cancel")


async def change_interview(a: MoveInterview, ctx: ToolContext) -> Any:
    c = _pipe(ctx).get(a.draft_id, a.candidate_id)
    iv = c.get("interview")
    if not iv or iv["status"] != "booked":
        raise ToolError(f"{c['name']} has no booked interview")
    cal, mins = _calendar(ctx), int(ctx.services.scheduling.data["slot_minutes"])
    role = _draft(ctx, a.draft_id)["title"].split(" - ")[0]
    if a.new_start:
        start = _parse_slot(a.new_start)
        await cal.move_event(iv["interviewer_email"], iv["event_id"], start, start + timedelta(minutes=mins))
        iv.update(start=start.isoformat(), end=(start + timedelta(minutes=mins)).isoformat())
        subject, body = f"Interview moved: {role}", f"Hi {_first_name(c['name'])},\n\nYour interview is now {_when(start)} at {iv['location']}.\n\n{_signoff(ctx)}"
    else:
        await cal.cancel_event(iv["interviewer_email"], iv["event_id"])
        iv["status"] = "cancelled"
        _pipe(ctx).move(a.draft_id, a.candidate_id, "interested", by=ctx.agent, note="interview cancelled")
        subject, body = f"Interview cancelled: {role}", f"Hi {_first_name(c['name'])},\n\nWe've cancelled your interview. We'll be in touch about another time.\n\n{_signoff(ctx)}"
    mid = await _mail(ctx).send(c["email"], subject, body)
    _pipe(ctx).log_message(a.draft_id, a.candidate_id, "out", "email", subject, body, mid, by=ctx.actor.id)
    _pipe(ctx).save()
    return {"done": subject}


def lifecycle_tools() -> list[Tool]:
    R = Role
    return [
        Tool("pipeline_overview", "Every job with candidates, and how many are at each stage.", PipelineOverview, pipeline_overview),
        Tool("add_to_pipeline", "Add found candidates to a job's pipeline (talent pool ids, or downloaded Resdex profiles).", AddToPipeline, add_to_pipeline),
        Tool("list_pipeline", "Candidates in a job's pipeline with their stage, review status and interview.", ListPipeline, list_pipeline),
        Tool("get_review_material", "The job's requirements and one candidate's profile, for writing a review.", GetReviewMaterial, get_review_material),
        Tool("save_review", "Save an evidence review: for each requirement, shown / partly / not shown and the evidence. No scores or verdicts.",
             SaveReview, save_review),
        Tool("draft_email", "Draft an email to shortlisted candidates. Nothing is sent.", DraftEmail, draft_email, min_role=R.recruiter),
        Tool("send_emails", "Send an email draft from the connected mailbox. Needs a recruiter's approval.", SendEmails, send_emails,
             needs_approval=True, approver_role=R.recruiter, min_role=R.recruiter, summarize=lambda a: "Send emails to candidates", preview=_preview_send_emails),
        Tool("check_inbox", "Fetch new replies from candidates and match them to their pipeline.", CheckInbox, check_inbox),
        Tool("record_reply", "Record what a candidate's reply means: interested, declined, question, chose_slot or other.", RecordReply, record_reply),
        Tool("draft_reply", "Draft an answer to a candidate's email. Nothing is sent.", DraftReply, draft_reply),
        Tool("send_reply", "Send a drafted reply. Needs a recruiter's approval.", SendReply, send_reply,
             needs_approval=True, approver_role=R.recruiter, summarize=lambda a: "Reply to a candidate", preview=_preview_send_reply),
        Tool("find_slots", "Free interview slots in the store interviewer's calendar over the next days.", FindSlots, find_slots),
        Tool("offer_slots", "Email a candidate interview times to choose from. Needs approval.", OfferSlots, offer_slots,
             needs_approval=True, approver_role=R.recruiter, summarize=lambda a: "Offer interview times",
             preview=lambda a, ctx: "\n\n".join(_slots_email(ctx, a))),
        Tool("book_interview", "Book an interview in the interviewer's calendar and email the candidate a confirmation. Needs approval.",
             BookInterview, book_interview, needs_approval=True, approver_role=R.recruiter, summarize=lambda a: "Book an interview", preview=_preview_book),
        Tool("change_interview", "Move (new_start) or cancel (no new_start) a booked interview and tell the candidate. Needs approval.",
             MoveInterview, change_interview, needs_approval=True, approver_role=R.recruiter,
             summarize=lambda a: "Move an interview" if a.new_start else "Cancel an interview"),
    ]
