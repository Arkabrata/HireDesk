"""Public demo mode and serverless hosting: signed sessions, locked settings, runs streamed in one request."""

import json

from fastapi.testclient import TestClient

from app.auth.users import UserStore
from app.config import Settings
from app.main import create_app
from app.storage import MemoryJsonStore
from app.tools.roles import Role

DEMO = {"email": "demo@example.com", "password": "demo-password-1"}


def test_a_signed_session_works_on_another_instance_and_can_be_ended():
    store = MemoryJsonStore()
    a = UserStore(store, secret="shared-secret")
    a.create("hr@example.com", "HR", Role.hr_admin, "a-long-passphrase")
    token = a.sign_in("hr@example.com", "a-long-passphrase", "test").token
    b = UserStore(store, secret="shared-secret")  # a second server instance with the same secret
    assert b.session_user(token)["email"] == "hr@example.com"
    assert UserStore(store, secret="other-secret").session_user(token) is None
    payload, sig = token.rsplit(".", 1)
    assert b.session_user(payload + "." + "0" * len(sig)) is None  # tampered
    a.end_sessions("hr@example.com")  # deactivate or password reset
    assert UserStore(store, secret="shared-secret").session_user(token) is None


def demo_client():
    s = Settings(use_fake_connectors=True, dev_header_auth=False, demo_mode=True, llm_provider="claude",
                 demo_delay_seconds=0, admin_email=DEMO["email"], admin_password=DEMO["password"], session_secret="s3cret")
    c = TestClient(create_app(s), follow_redirects=False)
    assert c.post("/auth/login", json=DEMO).status_code == 200
    return c


def test_demo_mode_is_read_only_and_shows_its_login():
    c = demo_client()
    assert c.get("/auth/setup").json()["demo_login"] == DEMO
    assert c.get("/hr/system").json()["demo"] is True
    for method, url, body in [("put", "/hr/settings/llm", {"provider": "openai", "model": "m", "api_key": "k" * 20}),
                              ("put", "/hr/settings/boards/naukri", {"mode": "practice"}),
                              ("put", "/hr/settings/company", {"name": "X"}),
                              ("post", "/hr/settings/users", {"email": "x@example.com", "password": "a-long-passphrase"}),
                              ("patch", f"/hr/settings/users/{DEMO['email']}", {"role": "recruiter"}),
                              ("post", "/auth/password", {"current": DEMO["password"], "new": "another-passphrase"}),
                              ("post", "/auth/setup", {"email": "y@example.com", "password": "a-long-passphrase"})]:
        r = getattr(c, method)(url, json=body)
        assert r.status_code == 403 and "public demo" in r.json()["detail"], url
    boards = {b["id"]: b for b in c.get("/hr/boards").json()}
    assert all(boards[b]["connected"] for b in ("naukri", "indeed", "linkedin"))  # practice boards ready to post to


def test_a_run_streams_in_the_same_request_with_the_demo_model():
    c = demo_client()
    with c.stream("POST", "/hr/runs/stream", json={"message": "How are the Bengaluru store roles doing this week?"}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert events[0]["type"] == "run_created" and events[0]["run_id"].startswith("run_")
    assert events[-1]["type"] == "run_done" and events[-1]["status"] == "done"
    assert any(e["type"] == "reply" for e in events)
