import asyncio
import base64
import json
import os
import stat

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.hiring.darwinbox import DarwinboxConnector
from app.hiring.greythr import TOKEN_URL as GREYTHR_TOKEN, GreytHRConnector
from app.hiring.keka import KekaHireAdapter
from app.hiring.practice import NotConnectedHiringSystem, PracticeHiringSystem
from app.hiring.registry import CONNECTORS
from app.hiring.workday import WorkdayConnector
from app.hiring.zoho_recruit import ZohoRecruitConnector
from app.integrations.store import LocalSecretStore, MemorySecretStore
from app.main import create_app

ADMIN = {"X-User-Id": "admin_1", "X-User-Role": "hr_admin"}
REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
SECRET, API_KEY, CLIENT_ID = "s3cr3t-VALUE-9876", "apikey-VALUE-5432", "client-id-0001"
KEKA = {"env": "sandbox", "tenant": "https://yourcompany.kekademo.com", "client_id": CLIENT_ID, "client_secret": SECRET, "api_key": API_KEY}


def client(store=None, fakes=True):
    return TestClient(create_app(Settings(use_fake_connectors=fakes), secret_store=store or MemorySecretStore()))


def no_secrets(text: str) -> None:
    assert SECRET not in text and API_KEY not in text


def run(coro):
    return asyncio.run(coro)


def mock(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---- registry ----

def test_every_connector_describes_its_settings_and_capabilities():
    assert set(CONNECTORS) == {"practice", "keka", "greythr", "workday", "zoho_recruit", "darwinbox"}
    for spec in CONNECTORS.values():
        pub = spec.public()
        assert pub["name"] and pub["description"] and pub["capabilities"]
        assert all(f["label"] for f in pub["fields"])
    # each connector class implements the full HiringSystem surface plus a connection test
    for cls in (KekaHireAdapter, GreytHRConnector, WorkdayConnector, ZohoRecruitConnector, DarwinboxConnector, PracticeHiringSystem):
        for m in ("create_job", "publish_job", "close_job", "list_jobs", "add_candidate", "test_connection"):
            assert callable(getattr(cls, m)), (cls, m)


# ---- settings API ----

def test_only_hr_admins_can_see_or_change_hiring_systems():
    c = client()
    assert c.get("/hr/settings/hiring", headers=REC).status_code == 403
    assert c.put("/hr/settings/hiring/keka", json=KEKA, headers=REC).status_code == 403
    body = c.get("/hr/settings/hiring", headers=ADMIN).json()
    assert body["in_use"]["id"] == "practice" and body["active"] is None
    assert c.get("/hr/system", headers=REC).json()["hiring_system"]["id"] == "practice"  # everyone can see which one
    assert [x["id"] for x in body["connectors"]][:2] == ["practice", "keka"]


def test_saving_is_write_only_and_activating_switches_the_agents():
    c = client()
    v = c.put("/hr/settings/hiring/keka", json=KEKA, headers=ADMIN).json()
    assert v["values"]["tenant"] == "yourcompany" and v["values"]["client_secret"] == "…9876" and not v["active"]
    no_secrets(json.dumps(v) + c.get("/hr/settings/hiring", headers=ADMIN).text
               + json.dumps([e.detail for e in c.app.state.audit.events()], default=str))
    assert isinstance(c.app.state.services.hiring, PracticeHiringSystem)  # saved but not active yet

    c.post("/hr/settings/hiring/keka/activate", headers=ADMIN)
    s = c.app.state.services
    assert isinstance(s.hiring, KekaHireAdapter) and s.hiring.base == "https://yourcompany.kekademo.com/api/v1" and s.hiring_name == "Keka Hire"

    # change only the environment; blank secrets keep the saved ones, and the active connector is rebuilt
    c.put("/hr/settings/hiring/keka", json={"env": "live", "tenant": "yourcompany", "client_id": ""}, headers=ADMIN)
    assert c.app.state.services.hiring.base == "https://yourcompany.keka.com/api/v1"

    # switch to another HRMS
    c.put("/hr/settings/hiring/zoho_recruit", json={"dc": "in", "client_id": "zc", "client_secret": SECRET, "refresh_token": "r"}, headers=ADMIN)
    c.post("/hr/settings/hiring/zoho_recruit/activate", headers=ADMIN)
    assert isinstance(c.app.state.services.hiring, ZohoRecruitConnector) and c.app.state.services.hiring_id == "zoho_recruit"

    c.delete("/hr/settings/hiring/zoho_recruit", headers=ADMIN)
    assert isinstance(c.app.state.services.hiring, PracticeHiringSystem)  # back to the default


def test_validation_and_missing_fields():
    c = client()
    r = c.put("/hr/settings/hiring/greythr", json={"domain": "yourcompany.greythr.com"}, headers=ADMIN)
    assert r.status_code == 400 and "API user name" in r.json()["detail"]
    assert c.put("/hr/settings/hiring/keka", json={**KEKA, "tenant": "bad tenant!"}, headers=ADMIN).status_code == 400
    assert c.put("/hr/settings/hiring/zoho_recruit", json={"dc": "mars", "client_id": "a", "client_secret": "b", "refresh_token": "c"}, headers=ADMIN).status_code == 400
    assert c.post("/hr/settings/hiring/workday/activate", headers=ADMIN).status_code == 400  # not set up yet
    assert c.put("/hr/settings/hiring/nope", json={}, headers=ADMIN).status_code == 404


def test_practice_can_be_made_active_without_settings_and_survives_between_calls():
    c = client(fakes=False)
    assert c.get("/hr/settings/hiring", headers=ADMIN).json()["in_use"]["id"] == "none"
    c.post("/hr/settings/hiring/practice/activate", headers=ADMIN)
    assert isinstance(c.app.state.services.hiring, PracticeHiringSystem)
    assert "Practice system ready" in c.post("/hr/settings/hiring/practice/test", headers=ADMIN).json()["message"]


def test_changes_are_refused_from_other_machines_until_sso():
    remote = TestClient(create_app(Settings(use_fake_connectors=True), secret_store=MemorySecretStore()), client=("10.1.2.3", 5555))
    assert remote.get("/hr/settings/hiring", headers=ADMIN).json()["can_edit"] is False
    assert remote.put("/hr/settings/hiring/keka", json=KEKA, headers=ADMIN).status_code == 403
    assert remote.post("/hr/settings/hiring/practice/activate", headers=ADMIN).status_code == 403


def test_connection_test_success_and_safe_failure():
    c = client()
    c.put("/hr/settings/hiring/keka", json=KEKA, headers=ADMIN)

    def ok(req):
        if req.url.path == "/connect/token":
            assert req.url.host == "login.kekademo.com"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, json={"data": [{}], "totalRecords": 7})

    c.app.state.hiring_settings.http_factory = lambda: mock(ok)
    res = c.post("/hr/settings/hiring/keka/test", headers=ADMIN).json()
    assert res["ok"] and "7 job(s)" in res["message"]
    assert next(x for x in c.get("/hr/settings/hiring", headers=ADMIN).json()["connectors"] if x["id"] == "keka")["last_test"]["ok"]

    c.app.state.hiring_settings.http_factory = lambda: mock(lambda req: httpx.Response(401, text=f"bad secret {SECRET}"))
    res = c.post("/hr/settings/hiring/keka/test", headers=ADMIN).json()
    assert not res["ok"] and "Keka Hire didn't accept these keys" in res["message"]
    no_secrets(json.dumps(res))


def test_active_system_is_restored_at_startup_and_old_keka_keys_are_migrated():
    store = MemorySecretStore()
    store.put("keka", {"env": "sandbox", "tenant": "yourcompany", "client_id": CLIENT_ID, "client_secret": SECRET, "api_key": API_KEY, "updated_by": "admin_1"})
    c = client(store)
    assert isinstance(c.app.state.services.hiring, KekaHireAdapter)
    assert store.get("keka") is None and store.get("hiring:keka")["values"]["api_key"] == API_KEY
    assert isinstance(client(store).app.state.services.hiring, KekaHireAdapter)  # after a restart


def test_local_store_file_is_owner_only(tmp_path):
    store = LocalSecretStore(tmp_path / ".secrets" / "integrations.json")
    store.put("hiring:keka", {"values": {"api_key": API_KEY}})
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    store.delete("hiring:keka")
    assert store.get("hiring:keka") is None


def test_agents_get_a_clear_message_when_nothing_is_connected():
    from app.tools.registry import ToolError
    with pytest.raises(ToolError, match="Settings"):
        run(NotConnectedHiringSystem().list_jobs())


def test_drafts_record_which_system_holds_the_job():
    c = client()
    from app.hr_agent.tools import build_registry
    from app.tools.registry import ToolContext
    from app.tools.roles import Actor, Role
    reg, ctx = build_registry(), ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    d = json.loads(run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"], "pay_band": "₹17,000-20,000 per month"}, ctx)).content)["drafts"][0]
    run(reg.run_approved("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))
    saved = c.app.state.services.job_drafts[d["draft_id"]]
    assert saved["hr_system"] == "practice" and saved["hr_system_name"] == "practice hiring system"
    assert "practice hiring system" in c.put(f"/hr/jd/drafts/{d['draft_id']}", json={"pay_band": "x"}, headers=REC).json()["detail"]


# ---- connector request shapes (simulated vendors) ----

def test_greythr_token_and_headers():
    seen = []

    def h(req):
        seen.append(req)
        if str(req.url) == GREYTHR_TOKEN:
            return httpx.Response(200, json={"access_token": "gt", "expires_in": 3600})
        return httpx.Response(200, json={"data": [{"jobId": 5, "title": "Cashier", "status": "OPEN"}]})

    g = GreytHRConnector("yourcompany.greythr.com", "apiuser", SECRET, http=mock(h))
    jobs = run(g.list_jobs())
    assert jobs == [{"id": "5", "title": "Cashier", "status": "open", "boards": [], "applies": {}}]
    assert seen[0].headers["Authorization"] == "Basic " + base64.b64encode(f"apiuser:{SECRET}".encode()).decode()
    assert seen[0].headers["x-greythr-domain"] == "yourcompany.greythr.com"
    assert seen[1].headers["ACCESS-TOKEN"] == "gt" and seen[1].headers["x-greythr-domain"] == "yourcompany.greythr.com"


def test_zoho_creates_openings_and_associates_candidates():
    seen = []

    def h(req):
        seen.append(req)
        if "oauth/v2/token" in str(req.url):
            assert req.url.host == "accounts.zoho.in" and req.url.params["grant_type"] == "refresh_token"
            return httpx.Response(200, json={"access_token": "zt", "expires_in": 3600})
        assert req.headers["Authorization"] == "Zoho-oauthtoken zt" and req.url.host == "recruit.zoho.in"
        if req.url.path.endswith("/Job_Openings") or req.url.path.endswith("/Candidates"):
            return httpx.Response(201, json={"data": [{"code": "SUCCESS", "details": {"id": "700" if "Job" in req.url.path else "800"}}]})
        return httpx.Response(200, json={"data": [{"code": "SUCCESS"}]})

    z = ZohoRecruitConnector("in", "cid", SECRET, "refresh", http=mock(h))
    draft = {"draft_id": "jd_1", "title": "Cashier - HSR", "summary": "Billing", "location": "HSR Layout, Bengaluru",
             "experience_min": 0, "experience_max": 2, "vacancies": 2, "pay_band": "₹17,000-20,000 per month"}
    assert run(z.create_job(draft)) == {"job_id": "700", "status": "open"}
    assert json.loads(seen[1].content)["data"][0]["Posting_Title"] == "Cashier - HSR"
    assert run(z.add_candidate("700", {"name": "Ananya Rao", "phone": "+91 9"}, "naukri"))["candidate_id"] == "800"
    assoc = json.loads(seen[-1].content)["data"][0]
    assert seen[-1].url.path.endswith("/Candidates/actions/associate") and assoc == {"ids": ["800"], "jobids": ["700"], "comments": "Added by HireDesk"}


def test_workday_uses_refresh_token_and_hands_requisitions_to_people():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "wt", "expires_in": 3600})
        return httpx.Response(200, json={"data": [{"id": "JP-1", "title": "Store Manager"}]})

    w = WorkdayConnector("wd3-services1.myworkday.com", "yourcompany", "cid", SECRET, "refresh", http=mock(h))
    assert run(w.list_jobs())[0]["title"] == "Store Manager"
    assert seen[0].url.path == "/ccx/oauth2/yourcompany/token" and b"grant_type=refresh_token" in seen[0].content
    assert seen[1].headers["Authorization"] == "Bearer wt" and "/ccx/api/recruiting/v4/yourcompany/jobPostings" in seen[1].url.path
    from app.connectors.base import VendorActionUnsupported
    with pytest.raises(VendorActionUnsupported, match="Workday"):
        run(w.create_job({"title": "x"}))


def test_darwinbox_sends_api_key_and_basic_auth():
    seen = []
    d = DarwinboxConnector("yourcompany.darwinbox.in", API_KEY, "apiuser", SECRET,
                           http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"requisition_id": 42})),
                                                  auth=("apiuser", SECRET)))
    assert run(d.create_job({"draft_id": "jd_1", "title": "Cashier", "summary": "s", "location": "HSR Layout, Bengaluru"}))["job_id"] == "42"
    assert json.loads(seen[0].content)["api_key"] == API_KEY and seen[0].headers["Authorization"].startswith("Basic ")
