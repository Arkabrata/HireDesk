"""Demo mode (LLM_PROVIDER=demo): stands in for the model so the console runs without an API key.

It only decides which tool to call next, by reading the request and earlier tool results. The tools,
approvals, connectors and events it drives are the real ones. Understands a few request shapes: hire for
stores (post + find + invite), a weekly status report, and a request that filters on protected traits.
"""

from __future__ import annotations

import asyncio
import json
import re
from itertools import count
from typing import Any

from app.data import seed
from app.guards.fairness import protected_traits_in
from app.llm.fake import message, text, tool_use

_ids = count(1)
LANGS = ["Kannada", "Hindi", "Tamil", "Telugu", "Marathi", "Gujarati"]
ROLES = {"cashier": "cashier", "visual merch": "visual_merchandiser", "picker": "picker_packer", "packer": "picker_packer"}
ROLE_TITLES = {k: v["title"] for k, v in seed.ROLE_TEMPLATES.items()}


def _tu(name: str, args: dict) -> Any:
    return tool_use(f"demo_{next(_ids)}", name, args)


def _results(messages: list[dict]) -> list[str]:
    last = messages[-1]["content"] if messages else ""
    return [b["content"] for b in last if isinstance(b, dict) and b.get("type") == "tool_result"] if isinstance(last, list) else []


def _all_results(messages: list[dict]) -> list[str]:
    return [b["content"] for m in messages if isinstance(m["content"], list) for b in m["content"]
            if isinstance(b, dict) and b.get("type") == "tool_result"]


def _delegated_draft(messages: list[dict]) -> str | None:
    for m in messages:
        if m["role"] == "assistant":
            for b in m["content"]:
                if getattr(b, "type", None) == "tool_use" and b.name == "delegate":
                    found = re.findall(r"jd_[0-9a-f]{8}", b.input.get("task", ""))
                    if found:
                        return found[0]
    return None


def _json(s: str) -> dict:
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return {}


def _role(t: str) -> str:
    low = t.lower()
    return next((v for k, v in ROLES.items() if k in low), "fashion_consultant")


def _stores(t: str) -> list[str]:
    low = t.lower()
    found = [s["id"] for s in seed.STORES if s["area"].lower() in low or s["area"].split()[0].lower() in low]
    return found or ["blr-indiranagar", "blr-koramangala", "blr-hsr"]


def _pay(t: str) -> str | None:
    m = re.search(r"₹\s?[\d,]+\s*[-–]\s*₹?\s?[\d,]+", t)
    return f"{m.group(0)} per month" if m else None


def _boards(t: str) -> list[str]:
    from app.boards.catalog import PLUGINS
    low = t.lower()
    boards = [b for b in PLUGINS if re.search(rf"\b{b}\b", low)]
    return boards  # empty: use the boards HR switched on in Settings


class DemoProvider:
    def __init__(self, delay: float = 1.2) -> None:
        self.delay = delay

    async def complete(self, *, system: str, tools: list[dict], messages: list[dict]) -> Any:
        if self.delay:
            await asyncio.sleep(self.delay)
        step = sum(1 for m in messages if m["role"] == "assistant")
        task = messages[0]["content"] if isinstance(messages[0]["content"], str) else ""
        agent = "coordinator" if system.startswith("You are the Coordinator") else \
            re.match(r"You are the (.+?) agent", system).group(1).lower().replace(" ", "_") if system.startswith("You are the ") else "single"
        handler = getattr(self, f"_{agent}", None)
        if handler is None:
            return message(text("Demo mode supports the agent console (/console). Set LLM_PROVIDER=claude for chat."))
        return handler(step, task, messages)

    # ---- coordinator ----
    def _coordinator(self, step: int, task: str, messages: list[dict]) -> Any:
        low = task.lower()
        traits = protected_traits_in(task)
        if traits:
            return message(text(f"I can't search or filter on {', '.join(traits)}. HireDesk doesn't filter candidates on "
                                "protected traits.\n\nI can search by location, languages, shifts and retail experience instead. "
                                "Want me to do that?"))
        if any(w in low for w in ["how are", "status", "report", "doing"]):
            if step == 0:
                return message(text("I'll ask Posting for this week's numbers."),
                               _tu("delegate", {"agent": "posting", "task": "Report on all open jobs: boards they are live on and applies per board."}))
            return message(text(_results(messages)[0].split("\n", 1)[-1]))
        if any(w in low for w in ["email", "shortlisted", "interview", "schedule"]) and "hire " not in low:
            return self._coordinator_followup(step, messages)
        return self._coordinator_hire(step, task, messages)

    def _coordinator_hire(self, step: int, task: str, messages: list[dict]) -> Any:
        low = task.lower()
        role, stores = _role(task), _stores(task)
        if step == 0:
            names = ", ".join(s["area"] for s in seed.STORES if s["id"] in stores)
            langs = [l for l in LANGS if l.lower() in low]
            shifts = [s for s in ["morning", "evening", "night", "weekend"] if s in low]
            near = next((s["area"] for s in seed.STORES if s["id"] in stores and s["area"] == "Koramangala"), None) or \
                next(s["area"] for s in seed.STORES if s["id"] == stores[0])
            return message(
                text("Plan: Job Writer drafts the ads while Sourcing searches. Then Posting posts, Sourcing fills the pipeline, and Reviewer reviews."),
                _tu("delegate", {"agent": "job_writer", "task": f"Draft {ROLE_TITLES[role]} ads for these stores: {names} "
                                 f"(store ids {', '.join(stores)}). Role template {role}. "
                                 + (f"Boards: {', '.join(_boards(task))}." if _boards(task) else "Boards: the connected defaults.")
                                 + (f" Pay band: {_pay(task)}." if _pay(task) else "")}),
                _tu("delegate", {"agent": "sourcing", "task": f"Find {ROLE_TITLES[role]} candidates in Bengaluru near {near}"
                                 + (f", speaking {', '.join(langs)}" if langs else "") + (f", for {', '.join(shifts)} shifts" if shifts else "")
                                 + ". Search the own talent pool and Resdex" + (", and write a LinkedIn Recruiter search." if "linkedin" in low else ".")}),
            )
        if step == 1:
            reports = "\n".join(_results(messages))
            drafts = re.findall(r"jd_[0-9a-f]{8}", reports)
            cands = sorted(set(re.findall(r"cand_\d{3}", reports)))
            if not drafts:
                writer = next((r.split("\n", 1)[-1].strip() for r in _results(messages) if "Job Writer report" in r[:40]), "The ads couldn't be drafted.")
                return message(text(f"Here's where things stand:\n- {writer}\n- Nothing was posted. Fix that, then ask me again."))
            m = re.search(r"Boards: ([a-z_, ]+)\.", reports)
            boards = _boards(task) or ([b.strip() for b in m.group(1).split(",")] if m else [])
            calls = [_tu("delegate", {"agent": "posting", "task": f"Create jobs in the hiring system from drafts {', '.join(drafts)}, then publish them to {', '.join(boards)}."})]
            if cands and drafts:
                calls.append(_tu("delegate", {"agent": "sourcing", "task": f"Add candidates {', '.join(cands)} to the pipeline of job ad {drafts[0]}."}))
            return message(text("Drafts ready. Posting the jobs and filling the pipeline."), *calls)
        if step == 2:
            draft = next(iter(re.findall(r"jd_[0-9a-f]{8}", "\n".join(_all_results(messages)))), None)
            if draft and any("Sourcing report" in r and "pipeline" in r for r in _results(messages)):
                return message(text("Asking Reviewer to review everyone in the pipeline."),
                               _tu("delegate", {"agent": "reviewer", "task": f"Review every candidate in the pipeline for {draft}."}))
        reports = [r.split("\n", 1)[-1].strip() for r in _all_results(messages) if " report:" in r[:40]]
        posting = next((r for r in reports if "live on" in r or "Stopped" in r), "")
        review = next((r for r in reports if r.startswith("Reviewed")), "")
        lines = [f"- {posting.splitlines()[0]}"] if posting else []
        if review:
            lines += [f"- {review.splitlines()[0]}", "- Next: shortlist the people you want in the Pipeline tab, then ask me to email them and set up interviews."]
        return message(text("Here's where things stand:\n" + "\n".join(lines)))

    def _coordinator_followup(self, step: int, messages: list[dict]) -> Any:
        if step == 0:
            return message(text("Checking the pipelines."), _tu("pipeline_overview", {}))
        jobs = _json(_all_results(messages)[0]).get("jobs") if _all_results(messages) else None
        job = next((j for j in (jobs if isinstance(jobs, list) else []) if j["counts"].get("shortlisted")), None)
        draft = _delegated_draft(messages) or (job or {}).get("draft_id")
        if draft is None:
            return message(text("Nobody is shortlisted yet. Shortlist candidates in the Pipeline tab, then ask me again."))
        plan = [("outreach", f"Email the shortlisted candidates for job ad {draft}."),
                ("inbox", f"Check the inbox for replies about job ad {draft} and handle them."),
                ("scheduler", f"Offer interview slots to the interested candidates for job ad {draft}."),
                ("inbox", f"Check the inbox for slot choices about job ad {draft}."),
                ("scheduler", f"Book interviews for candidates who chose a slot for job ad {draft}.")]
        if 1 <= step <= len(plan):
            agent, t = plan[step - 1]
            return message(_tu("delegate", {"agent": agent, "task": t}))
        reports = [r.split("\n", 1)[-1].strip().splitlines()[0] for r in _all_results(messages)[1:]]
        return message(text("Here's where things stand:\n" + "\n".join(f"- {r}" for r in reports)))

    # ---- specialists ----
    def _job_writer(self, step: int, task: str, messages: list[dict]) -> Any:
        if step == 0:
            return message(_tu("list_stores", {"city": "Bengaluru"}))
        if step == 1:
            ids = re.findall(r"blr-[a-z]+", task) or _stores(task)
            args = {"role_template": _role(task), "store_ids": ids, "summary_languages": ["English", "Kannada"]}
            if _boards(task):
                args["boards"] = _boards(task)
            if _pay(task):
                args["pay_band"] = _pay(task)
            return message(_tu("draft_job_ad", args))
        first = _results(messages)[0]
        data = _json(first)
        if not data:
            return message(text(f"Couldn't draft the ads. {first.removeprefix('Error: ')}"))
        drafts = data.get("drafts", [])
        missing = [d["draft_id"] for d in drafts if d["missing_fields"]]
        placeholder = any(d["warnings"] for d in drafts)
        return message(text(f"Drafted {len(drafts)} ads: {', '.join(d['draft_id'] for d in drafts)}.\n"
                            + (f"Boards: {', '.join(drafts[0]['boards'])}.\n" if drafts and drafts[0]["boards"] else "")
                            + ("No missing board fields." if not missing else f"Missing fields on {', '.join(missing)}.")
                            + ("\nPay is a placeholder: the real pay band is needed before posting." if placeholder else "")))

    def _sourcing(self, step: int, task: str, messages: list[dict]) -> Any:
        if "pipeline" in task.lower():
            draft = re.findall(r"jd_[0-9a-f]{8}", task)[0]
            if step == 0:
                return message(_tu("add_to_pipeline", {"draft_id": draft, "candidate_ids": re.findall(r"cand_\d{3}", task)}))
            added = _json(_results(messages)[0]).get("added", [])
            return message(text(f"Added {len(added)} candidates to the pipeline of {draft}: {', '.join(added)}."))
        return self._sourcing_search(step, task, messages)

    def _sourcing_search(self, step: int, task: str, messages: list[dict]) -> Any:
        low = task.lower()
        langs = [l for l in LANGS if l.lower() in low]
        shifts = [s for s in ["morning", "evening", "night", "weekend"] if s in low]
        near = next((s["area"] for s in seed.STORES if s["area"].lower() in low), None)
        filters = {"city": "Bengaluru", "near_area": near, "radius_km": 5, "role_family": "store", "languages": langs, "shifts": shifts}
        if step == 0:
            return message(_tu("search_talent_pool", {"filters": filters, "query": "retail sales"}),
                           _tu("search_resdex", {"filters": {"city": "Bengaluru", "languages": langs}, "keywords": ["retail", "sales"]}))
        if step == 1:
            if "linkedin" in low:
                return message(_tu("build_linkedin_search", {"role_template": _role(task), "location": "Bengaluru", "skills": ["retail", "apparel"]}))
            return self._sourcing_report(messages)
        return self._sourcing_report(messages)

    def _sourcing_report(self, messages: list[dict]) -> Any:
        found = [b["content"] for m in messages if isinstance(m["content"], list) for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
        pool = next((_json(c) for c in found if '"results"' in c), {})
        rdx = next((_json(c) for c in found if '"previews"' in c), {})
        li = any('"keywords"' in c for c in found)
        people = "; ".join(f"{r['candidate_id']} {r['name']} ({r['area']}, {r['distance_km']} km)" for r in pool.get("results", []))
        return message(text(f"Own talent pool: {pool.get('count', 0)} consented candidates: {people or 'none'}.\n"
                            f"Naukri Resdex: {rdx.get('count', 0)} previews, contact hidden until a licensed download.\n"
                            + ("LinkedIn Recruiter search is ready for the recruiter to run." if li else "")))

    def _posting(self, step: int, task: str, messages: list[dict]) -> Any:
        if "report" in task.lower():
            if step == 0:
                return message(_tu("posting_report", {"status": "all"}))
            jobs = _json(_results(messages)[0]) if _results(messages) else []
            jobs = jobs if isinstance(jobs, list) else []
            if not jobs:
                return message(text("No jobs in the hiring system yet. Post a role first, then ask again."))
            return message(text("\n".join(f"{j['title']}: {j['status']}, live on {', '.join(j['live_on']) or 'no boards'}" for j in jobs)))
        if step == 0:
            return message(_tu("create_jobs", {"draft_ids": re.findall(r"jd_[0-9a-f]{8}", task)}))
        first = _results(messages)[0]
        last = _json(first)
        if not last:
            return message(text(f"Stopped: {first.removeprefix('Error: ')}"))
        if last.get("status") != "approved":
            what = "creating the jobs" if step == 1 else "publishing"
            state = "was rejected" if last.get("status") == "rejected" else "is still waiting for approval"
            return message(text(f"Stopped: {what} {state}." + (" The jobs exist in the hiring system but are not on any board." if step == 2 else "")))
        jobs = last.get("result", {}).get("jobs", [])
        if step == 1:
            return message(_tu("publish_jobs", {"job_ids": [j["job_id"] for j in jobs if "job_id" in j], "boards": _boards(task)}))
        boards = sorted({b for j in jobs for b in j.get("live_on", [])})
        notes = [n for j in jobs for n in j.get("notes", [])]
        return message(text(f"{len(jobs)} job{"s" if len(jobs) != 1 else ""} live on {', '.join(boards) or 'no boards yet'}: {', '.join(j['job_id'] for j in jobs)}."
                            + (" " + "; ".join(dict.fromkeys(notes)) + "." if notes else "")))

    def _outreach(self, step: int, task: str, messages: list[dict]) -> Any:
        if "email" not in task.lower():
            return self._outreach_whatsapp(step, task, messages)
        draft = re.findall(r"jd_[0-9a-f]{8}", task)[0]
        if step == 0:
            return message(_tu("list_pipeline", {"draft_id": draft, "stage": "shortlisted"}))
        if step == 1:
            p = _json(_results(messages)[0])
            ids = [c["candidate_id"] for c in p.get("candidates", []) if c["has_email"]]
            if not ids:
                return message(text("Nobody shortlisted with an email address; nothing sent."))
            role = p["job"]["title"].split(" - ")[0]
            body = (f"Hi {{first_name}},\n\nYou told us you're open to new roles, and we'd like to talk to you about a "
                    f"{role} role at {p['job']['title'].split(' - ')[-1]}" + (f", paying {p['job']['pay']}" if p["job"].get("pay") else "")
                    + ". Would you like to come in for a short interview?\n\n"
                    "Just reply to this email. If you'd rather not hear from us, reply STOP.\n\nThe hiring team")
            return message(_tu("draft_email", {"draft_id": draft, "candidate_ids": ids, "subject": f"{role} role at {p['job']['title'].split(' - ')[-1]}", "body": body}))
        if step == 2:
            return message(_tu("send_emails", {"email_draft_id": _json(_results(messages)[0])["email_draft_id"]}))
        last = _json(_results(messages)[0])
        if last.get("status") != "approved":
            return message(text("Stopped: sending the emails " + ("was rejected." if last.get("status") == "rejected" else "is still waiting for approval.")))
        sent = (last.get("result") or {}).get("sent_to", [])
        return message(text(f"Emailed {len(sent)} shortlisted candidates: {', '.join(sent).rstrip('.')}."))

    def _outreach_whatsapp(self, step: int, task: str, messages: list[dict]) -> Any:
        cands = re.findall(r"cand_\d{3}", task)
        role = (re.search(r"walk-in for (.+?)\. Language", task) or re.search(r"for (.+)", task)).group(1)
        lang = "English"  # demo mode can't translate; with Claude, Outreach writes in the language asked for
        if step == 0:
            msg = (f"Hi! You told us you're open to new roles. We're hiring a {role}. "
                   "Reply YES to book a walk-in interview, or STOP to opt out.")
            return message(_tu("draft_outreach", {"candidate_ids": cands, "role": role, "language": lang, "channel": "whatsapp", "message": msg}))
        if step == 1:
            return message(_tu("send_outreach", {"draft_id": _json(_results(messages)[0])["draft_id"]}))
        last = _json(_results(messages)[0])
        if last.get("status") != "approved":
            return message(text("Stopped: sending the invites " + ("was rejected." if last.get("status") == "rejected" else "is still waiting for approval.")))
        return message(text(f"Invited {len(cands)} candidates on WhatsApp ({lang}): {', '.join(cands)}. The candidate assistant handles replies and bookings."))

    def _reviewer(self, step: int, task: str, messages: list[dict]) -> Any:
        draft = re.findall(r"jd_[0-9a-f]{8}", task)[0]
        if step == 0:
            return message(_tu("list_pipeline", {"draft_id": draft}))
        if step == 1:
            cands = [c["candidate_id"] for c in _json(_results(messages)[0]).get("candidates", []) if not c["reviewed"]]
            if not cands:
                return message(text("Reviewed 0 candidates: everyone in the pipeline already has a review."))
            return message(*[_tu("get_review_material", {"draft_id": draft, "candidate_id": c}) for c in cands])
        if step == 2:
            calls = []
            for r in _results(messages):
                m = _json(r)
                profile = m["candidate"]["profile"].lower()
                evidence, questions = [], []
                for req in m["job"]["requirements"] + m["job"]["key_skills"]:
                    words = [w for w in re.findall(r"[a-z]+", req.lower()) if len(w) > 3]
                    hits = [w for w in words if w in profile]
                    status = "shown" if words and len(hits) >= max(1, len(words) // 2) else "partly" if hits else "not_shown"
                    evidence.append({"requirement": req, "status": status, "evidence": ", ".join(hits) if hits else ""})
                    if status == "not_shown":
                        questions.append(f"Ask about: {req}")
                calls.append(_tu("save_review", {"draft_id": draft, "candidate_id": m["candidate"]["candidate_id"],
                                                 "evidence": evidence[:12], "questions_to_ask": questions[:4]}))
            return message(*calls)
        n = len(_results(messages))
        return message(text(f"Reviewed {n} candidates for {draft}: each has evidence against the job's requirements. A recruiter shortlists in the Pipeline tab."))

    def _inbox(self, step: int, task: str, messages: list[dict]) -> Any:
        draft = re.findall(r"jd_[0-9a-f]{8}", task)[0]
        if step == 0:
            return message(_tu("check_inbox", {}))
        if step == 1:
            replies = [r for r in _json(_results(messages)[0]).get("new_replies", []) if r["draft_id"] == draft]
            if not replies:
                return message(text("No new replies yet."))
            calls = []
            for r in replies:
                low = r["reply"].lower()
                if r["offered_slots"] and ("option" in low or "works for me" in low):
                    calls.append(_tu("record_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "intent": "chose_slot",
                                                      "summary": "Picked the first time offered", "chosen_slot": r["offered_slots"][0].split(" = ")[-1]}))
                elif "another job" in low or "not interested" in low or "thank you, but" in low:
                    calls.append(_tu("record_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "intent": "declined", "summary": "Has taken another job"}))
                elif "?" in low:
                    calls.append(_tu("record_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "intent": "question", "summary": r["reply"][:120]}))
                    calls.append(_tu("draft_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "body":
                        f"Hi {r['name'].split()[0]},\n\nThanks for asking. The hiring team will confirm shift timings and staff benefits when we speak. "
                        "Would you like to set up a short interview?\n\nThe hiring team"}))
                elif "interested" in low or "yes" in low:
                    calls.append(_tu("record_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "intent": "interested", "summary": r["reply"][:120]}))
                else:
                    calls.append(_tu("record_reply", {"draft_id": draft, "candidate_id": r["candidate_id"], "intent": "other", "summary": r["reply"][:120]}))
            return message(*calls)
        results = [_json(r) for r in _results(messages)]
        reply_ids = [r["reply_draft_id"] for r in results if "reply_draft_id" in r]
        if step == 2 and reply_ids:
            return message(*[_tu("send_reply", {"reply_draft_id": rid}) for rid in reply_ids])
        recorded = [r.get("recorded") for m in messages if isinstance(m["content"], list) for b in m["content"]
                    if isinstance(b, dict) and b.get("type") == "tool_result" for r in [_json(b["content"])] if r.get("recorded")]
        from collections import Counter
        c = Counter(recorded)
        parts = [f"{n} {k.replace('chose_slot', 'chose a time')}" for k, n in c.items()]
        return message(text("Replies handled: " + (", ".join(parts) if parts else "none") + (". Answered questions after approval." if reply_ids or step > 2 else ".")))

    def _scheduler(self, step: int, task: str, messages: list[dict]) -> Any:
        draft = re.findall(r"jd_[0-9a-f]{8}", task)[0]
        booking = "book" in task.lower()
        if step == 0:
            return message(_tu("list_pipeline", {"draft_id": draft, "stage": "slots_offered" if booking else "interested"}))
        cands = _json(_all_results(messages)[0]).get("candidates", [])
        if booking:
            chosen = [c for c in cands if c.get("chosen_slot")]
            if step == 1:
                if not chosen:
                    return message(text("Nobody has chosen a time yet."))
                return message(*[_tu("book_interview", {"draft_id": draft, "candidate_id": c["candidate_id"], "start": c["chosen_slot"]}) for c in chosen])
            booked = [(_json(r).get("result") or {}).get("booked") for r in _results(messages) if _json(r).get("status") == "approved"]
            return message(text(f"Booked {len(booked)} interview(s): {', '.join(b for b in booked if b)}." if booked else "No interviews booked (approval pending or rejected)."))
        if step == 1:
            if not cands:
                return message(text("Nobody is waiting for interview times."))
            return message(_tu("find_slots", {"draft_id": draft, "count": 3 * len(cands), "per_day": 2, "days_ahead": 7}))
        if step == 2:
            slots = [x["start"] for x in _json(_results(messages)[0]).get("slots", [])]
            if not slots:
                return message(text("No free slots in the next days; ask the interviewer for more time."))
            return message(*[_tu("offer_slots", {"draft_id": draft, "candidate_id": c["candidate_id"], "slots": slots[i::len(cands)][:3]})
                             for i, c in enumerate(cands)])
        n = sum(1 for r in _results(messages) if _json(r).get("status") == "approved")
        return message(text(f"Offered interview times to {n} interested candidate(s)."))

