import asyncio
import base64
import email
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.hr_agent.tools import build_registry
from app.main import create_app
from app.messaging.calendar import IST, GoogleCalendar, GraphCalendar, PracticeCalendar
from app.messaging.email import GmailMailbox, GraphMailbox, PracticeMailbox
from app.tools.registry import ToolContext
from app.tools.roles import Actor, Role
from tests.helpers import ADMIN

REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
SECRET = "mail-secret-VALUE-9876"


def run(coro):
    return asyncio.run(coro)


def mock(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def setup():
    c = TestClient(create_app(Settings(use_fake_connectors=True)))
    ctx = ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    reg = build_registry()
    d = json.loads(run(reg.execute("draft_job_ad", {"role_template": "fashion_consultant", "store_ids": ["blr-koramangala"],
                                                    "pay_band": "₹18,000-22,000 per month"}, ctx)).content)["drafts"][0]
    run(reg.execute("add_to_pipeline", {"draft_id": d["draft_id"], "candidate_ids": ["cand_001", "cand_002", "cand_006"]}, ctx))
    return c, reg, ctx, d["draft_id"]


# ---- connectors against simulated services ----

def test_graph_mail_sends_and_reads_the_hiring_mailbox():
    seen = []

    def h(req):
        seen.append(req)
        if "oauth2" in str(req.url):
            return httpx.Response(200, json={"access_token": "gt", "expires_in": 3600})
        if req.url.path.endswith("/sendMail"):
            return httpx.Response(202)
        return httpx.Response(200, json={"value": [{"internetMessageId": "<m1>", "from": {"emailAddress": {"address": "a@example.com"}},
                                                    "subject": "Re: Role", "body": {"content": "<p>Yes!</p>\nOn Mon, X wrote:\n> old"},
                                                    "receivedDateTime": "2026-12-02T10:00:00Z"}]})

    m = GraphMailbox("tenant", "cid", SECRET, "careers@example.com", mock(h))
    run(m.send("a@example.com", "Role", "Hello"))
    assert b"scope=https%3A%2F%2Fgraph.microsoft.com%2F.default" in seen[0].content
    assert seen[1].url.path == "/v1.0/users/careers@example.com/sendMail" and seen[1].headers["Authorization"] == "Bearer gt"
    msgs, cursor = run(m.fetch_new("2026-12-01T00:00:00Z"))
    assert msgs[0]["body"] == "Yes!" and msgs[0]["from"] == "a@example.com" and cursor == "2026-12-02T10:00:00Z"


def test_gmail_sends_a_raw_mime_message_with_threading():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "gm", "expires_in": 3600})
        return httpx.Response(200, json={"id": "x"})

    run(GmailMailbox("cid", SECRET, "refresh", "careers@example.com", mock(h)).send("a@example.com", "Re: Role", "Answer", reply_to="<m1>"))
    raw = json.loads(seen[1].content)["raw"]
    parsed = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=="))
    assert parsed["To"] == "a@example.com" and parsed["In-Reply-To"] == "<m1>" and "Answer" in parsed.get_payload()


def test_google_calendar_free_busy_and_booking():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "gc", "expires_in": 3600})
        if req.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {"m@example.com": {"busy": [{"start": "2026-12-03T05:30:00Z", "end": "2026-12-03T06:30:00Z"}]}}})
        return httpx.Response(200, json={"id": "evt9"})

    g = GoogleCalendar("cid", SECRET, "refresh", mock(h))
    start = datetime(2026, 12, 3, 10, 0, tzinfo=IST)
    busy = run(g.busy(["m@example.com"], start, start + timedelta(hours=9)))
    assert busy["m@example.com"][0][0].hour == 5
    assert run(g.create_event("m@example.com", "Interview", start, start + timedelta(minutes=30), ["a@example.com"], "HSR", "x")) == "evt9"
    assert seen[-1].url.params["sendUpdates"] == "all" and json.loads(seen[-1].content)["attendees"] == [{"email": "a@example.com"}]


def test_graph_calendar_get_schedule():
    def h(req):
        if "oauth2" in str(req.url):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        body = json.loads(req.content)
        assert body["schedules"] == ["m@example.com"]
        return httpx.Response(200, json={"value": [{"scheduleId": "m@example.com", "scheduleItems": [
            {"status": "busy", "start": {"dateTime": "2026-12-03T05:30:00"}, "end": {"dateTime": "2026-12-03T06:00:00"}}]}]})

    cal = GraphCalendar("t", "c", SECRET, "careers@example.com", mock(h))
    start = datetime(2026, 12, 3, 0, 0, tzinfo=IST)
    assert len(run(cal.busy(["m@example.com"], start, start + timedelta(days=1)))["m@example.com"]) == 1


def test_practice_calendar_has_lunch_and_respects_bookings():
    cal = PracticeCalendar()
    day = datetime(2026, 12, 3, 0, 0, tzinfo=IST)
    busy = run(cal.busy(["m@example.com"], day, day + timedelta(days=1)))["m@example.com"]
    assert any(b[0].hour == 13 for b in busy)


# ---- settings ----

def test_email_and_calendar_settings_are_admin_only_and_write_only():
    c = TestClient(create_app(Settings(use_fake_connectors=True)))
    assert c.get("/hr/settings/email", headers=REC).status_code == 403
    body = c.get("/hr/settings/email", headers=ADMIN).json()
    assert body["in_use"]["name"] == "Practice mailbox" and [x["id"] for x in body["connectors"]] == ["practice", "microsoft365", "google_workspace", "smtp_imap"]
    v = c.put("/hr/settings/email/microsoft365", json={"tenant_id": "t", "client_id": "c", "client_secret": SECRET, "mailbox": "careers@example.com"}, headers=ADMIN).json()
    assert v["values"]["client_secret"] == "…9876" and SECRET not in c.get("/hr/settings/email", headers=ADMIN).text
    c.post("/hr/settings/email/microsoft365/activate", headers=ADMIN)
    assert isinstance(c.app.state.services.mail, GraphMailbox)
    assert c.get("/hr/settings/calendar", headers=ADMIN).json()["in_use"]["name"] == "Practice calendars"
    bad = c.put("/hr/settings/scheduling", json={"interviewers": [{"name": "X", "email": "nope", "store_ids": []}]}, headers=ADMIN)
    assert bad.status_code == 422
    bad = c.put("/hr/settings/scheduling", json={"interviewers": [{"name": "X", "email": "x@example.com", "store_ids": ["mars"]}]}, headers=ADMIN)
    assert bad.status_code == 400


# ---- people stay in charge ----

def test_only_recruiters_shortlist_and_reviews_carry_no_scores():
    c, reg, ctx, draft = setup()
    with pytest.raises(PermissionError):
        c.app.state.services.pipeline.move(draft, "cand_001", "shortlisted", by="reviewer")
    out = run(reg.execute("save_review", {"draft_id": draft, "candidate_id": "cand_001", "score": 9,
                                          "evidence": [{"requirement": "Retail", "status": "shown", "evidence": "2 years"}]}, ctx))
    assert out.is_error and "score" in out.content
    out = run(reg.execute("save_review", {"draft_id": draft, "candidate_id": "cand_001",
                                          "evidence": [{"requirement": "Young and energetic", "status": "shown", "evidence": ""}]}, ctx))
    assert out.is_error and "age" in out.content
    ok = run(reg.execute("save_review", {"draft_id": draft, "candidate_id": "cand_001",
                                         "evidence": [{"requirement": "Retail experience", "status": "shown", "evidence": "2 years floor sales"}]}, ctx))
    assert not ok.is_error and c.app.state.services.pipeline.get(draft, "cand_001")["stage"] == "reviewed"


def test_only_shortlisted_candidates_can_be_emailed():
    c, reg, ctx, draft = setup()
    out = run(reg.execute("draft_email", {"draft_id": draft, "candidate_ids": ["cand_001"], "subject": "Role", "body": "Hi {first_name}"}, ctx))
    assert out.is_error and "Only shortlisted" in out.content
    c.put(f"/hr/pipeline/{draft}/cand_001", json={"stage": "shortlisted"}, headers=REC)
    out = json.loads(run(reg.execute("draft_email", {"draft_id": draft, "candidate_ids": ["cand_001"], "subject": "Role", "body": "Hi {first_name}, reply STOP to opt out"}, ctx)).content)
    sent = run(reg.run_approved("send_emails", {"email_draft_id": out["email_draft_id"]}, ctx))
    assert sent["sent_to"] == ["Ananya R."]
    mail = c.app.state.services.mail
    assert isinstance(mail, PracticeMailbox) and mail.sent[0]["body"].startswith("Hi Ananya,")
    assert c.app.state.services.pipeline.get(draft, "cand_001")["stage"] == "contacted"


def test_slots_are_never_offered_twice_and_double_bookings_are_refused():
    c, reg, ctx, draft = setup()
    slots = json.loads(run(reg.execute("find_slots", {"draft_id": draft, "count": 4, "per_day": 2}, ctx)).content)["slots"]
    assert len(slots) == 4 and all("1:00 PM" not in s["label"] for s in slots)  # lunch is busy
    pipe = c.app.state.services.pipeline
    for cid in ("cand_001", "cand_002"):
        pipe.get(draft, cid)["stage"] = "interested"
    run(reg.run_approved("offer_slots", {"draft_id": draft, "candidate_id": "cand_001", "slots": [slots[0]["start"]]}, ctx))
    with pytest.raises(Exception, match="already offered"):
        run(reg.run_approved("offer_slots", {"draft_id": draft, "candidate_id": "cand_002", "slots": [slots[0]["start"]]}, ctx))
    fresh = json.loads(run(reg.execute("find_slots", {"draft_id": draft, "count": 4, "per_day": 2}, ctx)).content)["slots"]
    assert slots[0]["start"] not in [s["start"] for s in fresh]
    assert {"start": slots[0]["start"], "label": slots[0]["label"], "held_for": "Ananya R."} in json.loads(
        run(reg.execute("find_slots", {"draft_id": draft}, ctx)).content)["held"]
    listed = json.loads(run(reg.execute("list_pipeline", {"draft_id": draft}, ctx)).content)
    assert listed["job"]["pay"] == "₹18,000-22,000 per month"
    assert next(x for x in listed["candidates"] if x["candidate_id"] == "cand_001")["offered_slots"] == [slots[0]["start"]]

    run(reg.run_approved("book_interview", {"draft_id": draft, "candidate_id": "cand_001", "start": slots[0]["start"]}, ctx))
    with pytest.raises(Exception, match="no longer free"):
        run(reg.run_approved("book_interview", {"draft_id": draft, "candidate_id": "cand_002", "start": slots[0]["start"]}, ctx))
    iv = pipe.get(draft, "cand_001")["interview"]
    assert iv["status"] == "booked" and iv["interviewer"] == "Store manager, Koramangala"

    run(reg.run_approved("change_interview", {"draft_id": draft, "candidate_id": "cand_001"}, ctx))
    assert pipe.get(draft, "cand_001")["interview"]["status"] == "cancelled" and pipe.get(draft, "cand_001")["stage"] == "interested"


def test_drafts_and_pipeline_survive_a_restart(monkeypatch):
    from app.hr_agent import services as svc
    from app.storage import MemoryJsonStore
    drafts, pipe, sched = MemoryJsonStore(), MemoryJsonStore(), MemoryJsonStore()
    monkeypatch.setattr(svc, "default_drafts_store", lambda s: drafts)
    monkeypatch.setattr(svc, "default_pipeline_stores", lambda s: (pipe, sched))
    _, _, _, draft = setup()
    c2 = TestClient(create_app(Settings(use_fake_connectors=True)))
    assert draft in c2.app.state.services.job_drafts
    assert c2.get(f"/hr/pipeline/{draft}", headers=REC).json()["candidates"]


def test_a_question_is_answered_once_unless_there_are_new_facts():
    c, reg, ctx, draft = setup()
    pipe = c.app.state.services.pipeline
    pipe.log_message(draft, "cand_002", "in", "email", "Re: Role", "What are the shift timings?", "<q1>")
    first = json.loads(run(reg.execute("draft_reply", {"draft_id": draft, "candidate_id": "cand_002", "body": "The team will confirm."}, ctx)).content)
    run(reg.run_approved("send_reply", {"reply_draft_id": first["reply_draft_id"]}, ctx))
    again = run(reg.execute("draft_reply", {"draft_id": draft, "candidate_id": "cand_002", "body": "The team will confirm."}, ctx))
    assert again.is_error and "already been answered" in again.content
    ok = run(reg.execute("draft_reply", {"draft_id": draft, "candidate_id": "cand_002", "body": "Shifts are 2-10 pm.", "follow_up": True}, ctx))
    assert not ok.is_error


def test_drafts_say_plainly_which_boards_are_not_connected():
    c = TestClient(create_app(Settings(use_fake_connectors=True)))
    ctx = ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    out = json.loads(run(build_registry().execute("draft_job_ad", {"role_template": "fashion_consultant", "store_ids": ["blr-koramangala"],
                                                                   "pay_band": "₹18,000-22,000 per month"}, ctx)).content)
    assert out["boards"]["posting_to"] == ["Careers page"] or out["boards"]["posting_to"][0].lower().startswith("careers")
    assert "Naukri" in " ".join(out["boards"]["not_connected"]) and "only reason" in out["boards"]["note"]
    assert "functional_area" not in out["drafts"][0] and "naukri_role" not in out["drafts"][0]
