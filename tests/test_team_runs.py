"""End to end: the coordinator and specialists (demo provider) run through the real tools, pause at
approvals, resume when a person decides, and stream every step as events."""

import json
import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.demo import DemoProvider
from app.main import create_app

REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
ADMIN = {"X-User-Id": "admin_1", "X-User-Role": "hr_admin"}
HIRE = "Hire fashion consultants for Indiranagar, Koramangala and HSR at ₹18,000-22,000 a month. Post on Naukri, LinkedIn and Indeed, and find Kannada speakers for evening shifts."


def app_client():
    from tests.helpers import connect_practice
    app = create_app(Settings(use_fake_connectors=True, approval_wait_seconds=10), provider=DemoProvider(delay=0))
    client = TestClient(app)
    connect_practice(client)
    return client


def wait_for(client, predicate, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def pending(client):
    return client.get("/hr/approvals", headers=REC).json()


def approve_all_until_done(client, run_id, headers=ADMIN, timeout=10.0):
    end = time.time() + timeout
    approved = []
    while time.time() < end:
        for p in client.get("/hr/approvals", headers=REC).json():
            client.post(f"/hr/approvals/{p['id']}/approve", headers=headers)
            approved.append(p["tool_name"])
        r = client.get(f"/hr/runs/{run_id}", headers=REC).json()
        if r["status"] != "running":
            return r, approved
        time.sleep(0.05)
    raise AssertionError("timed out")


def events_of(client, run_id):
    with client.stream("GET", f"/hr/runs/{run_id}/events", headers=REC) as r:
        return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]


def test_hire_run_writes_posts_sources_and_reviews_then_waits_for_shortlisting():
    with app_client() as client:
        run = client.post("/hr/runs", json={"message": HIRE}, headers=REC).json()
        first = wait_for(client, lambda: [p for p in pending(client) if p["tool_name"] == "create_jobs"])
        assert client.get(f"/hr/runs/{run['run_id']}", headers=REC).json()["status"] == "running"
        done, approved = approve_all_until_done(client, run["run_id"])
        assert approved == ["create_jobs", "publish_jobs"] and first
        assert "3 jobs live on" in done["reply"] and "Pipeline tab" in done["reply"]
        assert "\\n" not in done["reply"] and not done["reply"].count('"')

        jobs = [j for j in client.get("/hr/pipeline", headers=REC).json() if j["total"]]
        assert len(jobs) == 1 and jobs[0]["counts"]["reviewed"] == 3
        cands = client.get(f"/hr/pipeline/{jobs[0]['draft_id']}", headers=REC).json()["candidates"]
        assert all(c["review"]["evidence"] and "score" not in json.dumps(c["review"]) for c in cands)

        events = events_of(client, run["run_id"])
        handoffs = {(e["from"], e["to"]) for e in events if e["type"] == "handoff"}
        assert {("coordinator", a) for a in ("job_writer", "sourcing", "posting", "reviewer")} <= handoffs
        assert events[0]["type"] == "run_started" and events[-1]["type"] == "run_done"


def test_after_shortlisting_the_team_emails_handles_replies_and_books_interviews():
    with app_client() as client:
        run = client.post("/hr/runs", json={"message": HIRE}, headers=REC).json()
        approve_all_until_done(client, run["run_id"])
        job = next(j for j in client.get("/hr/pipeline", headers=REC).json() if j["total"])
        ids = [c["candidate_id"] for c in client.get(f"/hr/pipeline/{job['draft_id']}", headers=REC).json()["candidates"]]

        # nobody shortlisted yet: the team stops and says so
        early = client.post("/hr/runs", json={"message": "Email the shortlisted candidates and set up interviews"}, headers=REC).json()
        r, _ = approve_all_until_done(client, early["run_id"])
        assert "Nobody is shortlisted" in r["reply"]

        for cid in ids:  # a recruiter's decision, in the Pipeline tab
            assert client.put(f"/hr/pipeline/{job['draft_id']}/{cid}", json={"stage": "shortlisted"}, headers=REC).status_code == 200
        follow = client.post("/hr/runs", json={"message": "Email the shortlisted candidates and set up interviews"}, headers=REC).json()
        done, approved = approve_all_until_done(client, follow["run_id"], timeout=20)
        assert approved.count("send_emails") == 1 and approved.count("send_reply") == 1
        assert approved.count("offer_slots") == 2 and approved.count("book_interview") == 2
        assert "Booked 2 interview(s)" in done["reply"]

        cands = {c["candidate_id"]: c for c in client.get(f"/hr/pipeline/{job['draft_id']}", headers=REC).json()["candidates"]}
        stages = sorted(c["stage"] for c in cands.values())
        assert stages == ["question", "scheduled", "scheduled"]
        booked = [c for c in cands.values() if c["stage"] == "scheduled"]
        assert all(c["interview"]["status"] == "booked" and c["interview"]["interviewer"].startswith("Store manager") for c in booked)
        cal = client.app.state.services.calendar
        assert len([e for e in cal.events.values() if e["status"] == "confirmed"]) == 2
        mail = client.app.state.services.mail
        assert sum(1 for m in mail.sent if m["subject"].startswith("Interview confirmed")) == 2
        handoffs = {e["to"] for e in events_of(client, follow["run_id"]) if e["type"] == "handoff"}
        assert {"outreach", "inbox", "scheduler"} <= handoffs


def test_rejecting_creation_stops_posting():
    with app_client() as client:
        run = client.post("/hr/runs", json={"message": HIRE}, headers=REC).json()
        first = wait_for(client, lambda: [p for p in pending(client) if p["tool_name"] == "create_jobs"])
        client.post(f"/hr/approvals/{first[0]['id']}/reject", json={"reason": "wrong pay band"}, headers=REC)
        done = wait_for(client, lambda: (r := client.get(f"/hr/runs/{run['run_id']}", headers=REC).json())["status"] == "done" and r)
        assert "creating the jobs was rejected" in done["reply"]
        assert client.app.state.services.hiring.jobs == {}


def test_protected_trait_request_is_declined_without_delegating():
    with app_client() as client:
        run = client.post("/hr/runs", json={"message": "Find candidates near Indiranagar, only women under 25"}, headers=REC).json()
        done = wait_for(client, lambda: (r := client.get(f"/hr/runs/{run['run_id']}", headers=REC).json())["status"] == "done" and r)
        assert "can't search" in done["reply"]
        with client.stream("GET", f"/hr/runs/{run['run_id']}/events", headers=REC) as r:
            kinds = [json.loads(line[6:])["type"] for line in r.iter_lines() if line.startswith("data: ")]
        assert "handoff" not in kinds and "tool_call" not in kinds


def test_other_users_cannot_watch_a_run():
    with app_client() as client:
        run = client.post("/hr/runs", json={"message": "How are the store roles doing?"}, headers=REC).json()
        assert client.get(f"/hr/runs/{run['run_id']}", headers={"X-User-Id": "rec_2", "X-User-Role": "recruiter"}).status_code == 403


def test_hire_with_no_boards_connected_uses_the_careers_page_and_reports_honestly():
    app = create_app(Settings(use_fake_connectors=True, approval_wait_seconds=10), provider=DemoProvider(delay=0))
    with TestClient(app) as client:
        run = client.post("/hr/runs", json={"message": "Hire fashion consultants for Koramangala at ₹18,000-22,000 a month."}, headers=REC).json()
        done, approved = approve_all_until_done(client, run["run_id"])
        assert approved == ["create_jobs", "publish_jobs"]
        assert "live on careers_page" in done["reply"] and "waiting for approval" not in done["reply"]
        assert [j for j in client.get("/hr/pipeline", headers=REC).json() if j["total"]]

        run = client.post("/hr/runs", json={"message": "Hire fashion consultants for Koramangala on Naukri."}, headers=REC).json()
        done, approved = approve_all_until_done(client, run["run_id"])
        assert approved == [] and "isn't connected" in done["reply"] and "Nothing was posted" in done["reply"]
