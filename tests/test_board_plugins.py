import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app.boards.catalog import PLUGINS, AmplifyBoard, IndeedBoard
from app.boards.plugin import GenericBoard, PracticeBoard, build_payload
from app.config import Settings
from app.hr_agent.tools import build_registry
from app.integrations.store import MemorySecretStore
from app.main import create_app
from app.tools.registry import ToolContext
from app.tools.roles import Actor, Role
from tests.helpers import ADMIN, COMPANY, connect_practice

REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
KEY, SECRET = "board-key-VALUE-1234", "board-secret-VALUE-9876"
DRAFT = {"draft_id": "jd_1", "title": "Cashier - Saffron Basics, HSR Layout", "summary": "Billing & returns", "responsibilities": ["Billing"],
         "requirements": ["12th pass"], "location": "HSR Layout, Bengaluru", "key_skills": ["POS", "Billing"], "experience_min": 0,
         "experience_max": 2, "salary_min_annual": 204000, "salary_max_annual": 240000, "industry": "Retail", "work_mode": "in_office",
         "employment_type": "full_time", "vacancies": 2, "screener_questions": ["Which shifts can you work?"]}


def run(coro):
    return asyncio.run(coro)


def setup(store=None):
    c = TestClient(create_app(Settings(use_fake_connectors=True), secret_store=store or MemorySecretStore()))
    ctx = ToolContext(Actor("admin_1", Role.hr_admin), c.app.state.services, c.app.state.approvals)
    return c, build_registry(), ctx


def mock(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---- catalogue ----

def test_every_indian_portal_is_a_plugin_with_connection_and_posting_fields():
    assert list(PLUGINS) == ["naukri", "indeed", "linkedin", "iimjobs", "hirist", "apna", "workindia", "foundit", "shine",
                             "cutshort", "instahyre", "internshala", "careers_page"]
    for spec in PLUGINS.values():
        pub = spec.public()
        assert pub["posting_fields"] and all(p["api_name"] and p["from"] for p in pub["posting_fields"])
        if spec.access != "built_in":
            names = [f["name"] for f in pub["fields"]]
            assert names[0] == "mode" and "base_url" in names
            assert any(f["kind"] == "secret" for f in pub["fields"])


def test_payload_mapping_per_portal():
    nk = build_payload(PLUGINS["naukri"], DRAFT, COMPANY)
    assert nk["nationalLocations"] == ["Bengaluru"] and nk["keySkills"] == "POS, Billing" and nk["minSalary"] == 204000
    assert nk["companyWebsite"] == COMPANY["website"] and "&amp;" in nk["description"]
    apna = build_payload(PLUGINS["apna"], DRAFT, COMPANY)
    assert apna["salaryMin"] == 17000 and apna["salaryMax"] == 20000 and apna["city"] == "Bengaluru"  # monthly
    indeed = build_payload(PLUGINS["indeed"], DRAFT, COMPANY, {"employer_id": "E9"})
    assert indeed["location"] == {"city": "Bengaluru", "country": "IN"} and indeed["salary"]["period"] == "YEAR" and indeed["employerId"] == "E9"
    assert indeed["url"] == "https://careers.example.com?job=jd_1"
    li = build_payload(PLUGINS["linkedin"], DRAFT, COMPANY, {"organization_id": "42", "client_secret": SECRET})
    assert li["elements"][0]["integrationContext"] == "urn:li:organization:42" and li["elements"][0]["jobPostingOperationType"] == "CREATE"
    assert SECRET not in json.dumps(li)


# ---- settings ----

def test_only_admins_manage_boards_and_keys_are_write_only():
    c, _, _ = setup()
    assert c.get("/hr/settings/boards", headers=REC).status_code == 403
    assert {b["id"]: b["connected"] for b in c.get("/hr/boards", headers=REC).json()}["careers_page"] is True
    assert c.put("/hr/settings/boards/naukri", json={"mode": "practice"}, headers=REC).status_code == 403
    r = c.put("/hr/settings/boards/naukri", json={"mode": "production", "base_url": "https://amp.example"}, headers=ADMIN)
    assert r.status_code == 400 and "API key" in r.json()["detail"]
    v = c.put("/hr/settings/boards/naukri", json={"mode": "production", "base_url": "https://amp.example", "api_key": KEY, "secret_key": SECRET}, headers=ADMIN).json()
    assert v["values"]["api_key"] == "…1234" and v["state"] == "connected · production"
    text = json.dumps(v) + c.get("/hr/settings/boards", headers=ADMIN).text + json.dumps([e.detail for e in c.app.state.audit.events()], default=str)
    assert KEY not in text and SECRET not in text
    assert isinstance(c.app.state.services.boards.plugin("naukri"), AmplifyBoard)
    assert c.put("/hr/settings/boards/monster", json={"mode": "practice"}, headers=ADMIN).status_code == 404


def test_unconnected_boards_are_refused_and_connected_ones_are_listed():
    c, reg, ctx = setup()
    out = run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"], "boards": ["indeed"]}, ctx))
    assert out.is_error and "isn't connected" in out.content
    connect_practice(c, ("indeed", "apna"))
    c.post("/hr/settings/boards/apna/default", json={"on": False}, headers=ADMIN)
    listed = json.loads(run(reg.execute("list_job_boards", {}, ctx)).content)
    assert [b["id"] for b in listed] == ["indeed", "apna", "careers_page"]
    d = json.loads(run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"]}, ctx)).content)["drafts"][0]
    assert d["boards"] == ["indeed", "careers_page"]  # apna is connected but not used by default


# ---- publishing, sync, closing ----

def test_publish_sync_and_close_across_portals():
    c, reg, ctx = setup()
    connect_practice(c, ("naukri", "apna", "linkedin"))
    boards = ["naukri", "apna", "linkedin", "careers_page"]
    d = json.loads(run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"], "boards": boards,
                                                    "pay_band": "₹17,000-20,000 per month"}, ctx)).content)["drafts"][0]
    job_id = run(reg.run_approved("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))["jobs"][0]["job_id"]

    from app.hr_agent.tools import PublishJobs, _preview_publish
    assert _preview_publish(PublishJobs(job_ids=[job_id], boards=boards), ctx).startswith("Post to Naukri, apna, LinkedIn, Careers page through their APIs")

    res = run(reg.run_approved("publish_jobs", {"job_ids": [job_id], "boards": boards}, ctx))["jobs"][0]
    assert res["live_on"] == ["apna", "careers_page", "linkedin", "naukri"]
    draft = c.app.state.services.job_drafts[d["draft_id"]]
    naukri = c.app.state.services.boards.plugin("naukri")
    assert isinstance(naukri, PracticeBoard) and naukri.posted[draft["postings"]["naukri"]["board_job_id"]]["payload"]["minSalary"] == 204000

    first = c.post("/hr/boards/sync", headers=REC).json()
    assert first["new_applications"] == 3 and first["by_board"] == {"naukri": 1, "apna": 1, "linkedin": 1}
    assert c.post("/hr/boards/sync", headers=REC).json()["new_applications"] == 0
    assert c.app.state.services.hiring.jobs[job_id]["applies"] == {"naukri": 1, "apna": 1, "linkedin": 1}

    closed = run(reg.run_approved("close_job", {"job_id": job_id}, ctx))
    assert sorted(closed["taken_down_from"]) == ["apna", "careers_page", "linkedin", "naukri"]
    assert draft["postings"]["naukri"]["board_job_id"] in naukri.closed


def test_missing_portal_fields_stop_only_that_portal():
    c, reg, ctx = setup()
    connect_practice(c, ("naukri", "indeed"))
    c.put("/hr/settings/company", json={"name": "Saffron Street", "website": "", "careers_url": ""}, headers=ADMIN)
    d = json.loads(run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"], "boards": ["naukri", "indeed"],
                                                    "pay_band": "₹17,000-20,000 per month"}, ctx)).content)["drafts"][0]
    assert d["missing_fields"] == {"naukri": ["Company website"], "indeed": ["Apply link (careers page)"]}
    job_id = run(reg.run_approved("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))["jobs"][0]["job_id"]
    res = run(reg.run_approved("publish_jobs", {"job_ids": [job_id], "boards": ["naukri", "indeed"]}, ctx))["jobs"][0]
    assert res["live_on"] == [] and "Naukri: not sent, missing company website" in res["notes"]


def test_old_naukri_settings_become_plugin_connections():
    store = MemorySecretStore()
    store.put("naukri", {"env": "staging", "base_url": "https://amp.example", "api_key": KEY, "secret_key": SECRET,
                         "boards": ["naukri", "iimjobs"], "listing_type": "hot", "updated_by": "admin_1"})
    c, _, _ = setup(store)
    assert store.get("naukri") is None
    assert c.app.state.services.boards.connected() == ["naukri", "iimjobs", "careers_page"]
    assert store.get("board:iimjobs")["values"]["mode"] == "sandbox"


# ---- the real plugins' requests (simulated portals) ----

def test_amplify_plugin_sends_both_keys_and_the_target_board():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"jobId": 77, "jobUrl": "https://www.naukri.com/job/77"})

    b = AmplifyBoard(PLUGINS["iimjobs"], {"mode": "sandbox", "base_url": "https://amp.example", "api_key": KEY, "secret_key": SECRET,
                                          "listing_type": "hot"}, mock(h))
    assert run(b.publish(DRAFT, COMPANY)) == {"board_job_id": "77", "url": "https://www.naukri.com/job/77"}
    body = json.loads(seen[0].content)
    assert seen[0].headers["X-Api-Key"] == KEY and seen[0].headers["X-Secret-Key"] == SECRET
    assert body["boards"] == ["iimjobs"] and body["jobType"] == "hot" and seen[0].url.path == "/jobs/strict"


def test_on_request_portals_use_paths_from_settings():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={"data": {"id": "A-9", "url": "https://apna.co/j/A-9"}})

    values = {"mode": "production", "base_url": "https://partner.apna.example", "api_key": KEY, "create_path": "/v2/employer/jobs"}
    b = GenericBoard(PLUGINS["apna"], values, mock(h))
    assert run(b.publish(DRAFT, COMPANY)) == {"board_job_id": "A-9", "url": "https://apna.co/j/A-9"}
    assert seen[0].url.path == "/v2/employer/jobs" and seen[0].headers["X-Api-Key"] == KEY


def test_indeed_gets_a_token_then_sends_graphql():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.path.endswith("/tokens"):
            return httpx.Response(200, json={"access_token": "it", "expires_in": 3600})
        return httpx.Response(200, json={"data": {"jobsIngest": {"createSourcedJobPostings": {"results": [{"jobPosting": {"sourcedPostingId": "S1"}}]}}}})

    b = IndeedBoard(PLUGINS["indeed"], {"mode": "sandbox", "base_url": "https://apis.indeed.com", "client_id": "c", "client_secret": SECRET,
                                        "employer_id": "E9"}, mock(h))
    assert run(b.publish(DRAFT, COMPANY))["board_job_id"] == "S1"
    gql = json.loads(seen[1].content)
    assert seen[1].url.path == "/graphql" and seen[1].headers["Authorization"] == "Bearer it"
    assert gql["variables"]["input"]["jobPostings"][0]["employerId"] == "E9"


def test_naukri_reference_lists_load_for_the_jd_editor():
    c, _, _ = setup()
    connect_practice(c, ("naukri",))
    r = c.post("/hr/settings/boards/naukri/lists", headers=ADMIN).json()
    assert r["source"] == "practice" and r["counts"]["industries"] == 5
    assert "Retail" in c.get("/hr/boards/naukri/lists", headers=REC).json()["lists"]["industries"]
