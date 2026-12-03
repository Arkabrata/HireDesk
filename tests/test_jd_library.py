import asyncio
import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.jd.importer import JDImporter
from app.jd.library import JDLibrary
from app.main import create_app
from app.storage import MemoryJsonStore
from app.tools.registry import ToolContext
from app.tools.roles import Actor, Role

ADMIN = {"X-User-Id": "admin_1", "X-User-Role": "hr_admin"}
REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
MGR = {"X-User-Id": "mgr_1", "X-User-Role": "store_manager"}
NEW_ROLE = {"title": "Store Manager", "role_family": "store", "employment_type": "full_time",
            "summary": "Run a Saffron Street store: team, sales, stock and customer experience.",
            "responsibilities": ["- Lead and roster a team of 6-10", "Own monthly sales targets"],
            "requirements": ["3+ years running a fashion retail store", "Speaks English and Kannada"],
            "default_pay_band": "", "search_titles": ["store manager", "retail store manager"]}
BAD_JD = """Sales Girl
Smart and presentable sales girl needed for our store.
Key Responsibilities:
- Greet customers
- Keep displays tidy
Requirements:
- Female candidates only, age 18-25
- Speaks Kannada
Salary: ₹16,000 - ₹19,000 per month"""


def client():
    return TestClient(create_app(Settings(use_fake_connectors=True)))


def test_library_starts_with_the_four_roles_and_persists_changes():
    store = MemoryJsonStore()
    lib = JDLibrary(store)
    assert {t.id for t in lib.list()} == {"fashion_consultant", "cashier", "visual_merchandiser", "picker_packer"}
    assert JDLibrary(store)["cashier"]["search_titles"] == ["cashier", "billing executive", "retail cashier"]


def test_recruiter_adds_a_role_and_the_agents_can_draft_it():
    c = client()
    t = c.post("/hr/jd/templates", json=NEW_ROLE, headers=REC).json()
    assert t["id"] == "store_manager" and t["responsibilities"][0] == "Lead and roster a team of 6-10"
    assert c.post("/hr/jd/templates", json=NEW_ROLE, headers=MGR).status_code == 403

    services, approvals = c.app.state.services, c.app.state.approvals
    from app.hr_agent.tools import build_registry
    reg = build_registry()
    ctx = ToolContext(Actor("rec_1", Role.recruiter), services, approvals)
    listed = json.loads(asyncio.run(reg.execute("list_role_templates", {}, ctx)).content)
    assert any(r["id"] == "store_manager" and r["pay_needs_confirming"] for r in listed)
    out = json.loads(asyncio.run(reg.execute("draft_job_ad", {"role_template": "store_manager", "store_ids": ["blr-hsr"]}, ctx)).content)
    d = out["drafts"][0]
    assert d["title"].startswith("Store Manager") and d["warnings"] == ["No pay band yet; get the real one before posting"]

    li = json.loads(asyncio.run(reg.execute("build_linkedin_search", {"role_template": "store_manager", "location": "Bengaluru"}, ctx)).content)
    assert li["title_search"] == '("store manager" OR "retail store manager")'


def test_unknown_or_archived_roles_are_refused_with_a_pointer_to_the_library():
    c = client()
    c.post("/hr/jd/templates/cashier/archive", headers=ADMIN)
    from app.hr_agent.tools import build_registry
    ctx = ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    out = asyncio.run(build_registry().execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"]}, ctx))
    assert out.is_error and "JD library" in out.content and "fashion_consultant" in out.content


def test_saving_a_template_with_protected_traits_is_blocked_line_by_line():
    c = client()
    r = c.post("/hr/jd/templates", json={**NEW_ROLE, "title": "Salesman", "requirements": ["Male, unmarried, below 30 years"]}, headers=REC)
    assert r.status_code == 422
    issues = r.json()["detail"]["issues"]
    assert {i["field"] for i in issues} == {"title", "requirements"}
    assert set(issues[1]["traits"]) >= {"gender", "marital status", "age"}


def test_only_admins_archive_and_archived_roles_hide_by_default():
    c = client()
    assert c.post("/hr/jd/templates/cashier/archive", headers=REC).status_code == 403
    assert c.post("/hr/jd/templates/cashier/archive", headers=ADMIN).json()["archived"] is True
    assert "cashier" not in [t["id"] for t in c.get("/hr/jd/templates", headers=REC).json()]
    assert "cashier" in [t["id"] for t in c.get("/hr/jd/templates?include_archived=true", headers=REC).json()]
    c.post("/hr/jd/templates/cashier/restore", headers=ADMIN)
    assert "cashier" in [t["id"] for t in c.get("/hr/jd/templates", headers=REC).json()]


def test_import_splits_a_jd_and_flags_biased_lines():
    r = client().post("/hr/jd/import", json={"text": BAD_JD}, headers=REC).json()
    t = r["template"]
    assert r["source"] == "rules"
    assert t["responsibilities"] == ["Greet customers", "Keep displays tidy"] and t["requirements"] == ["Speaks Kannada"]
    assert t["default_pay_band"].startswith("₹16,000")
    flagged = " | ".join(f["text"] for f in r["flagged"])
    assert "Female candidates only" in flagged and "sales girl" in flagged.lower()


def test_claude_import_sends_a_json_schema_and_reads_the_result():
    sent = {}

    class FakeMessages:
        async def create(self, **kw):
            sent.update(kw)
            from types import SimpleNamespace
            body = {"title": "Sales Associate", "role_family": "store", "employment_type": "full_time", "summary": "Sell.",
                    "responsibilities": ["Greet customers"], "requirements": ["Speaks Kannada"], "default_pay_band": "₹16,000-19,000 per month",
                    "search_titles": ["sales associate"], "removed_lines": [{"text": "Female candidates only, age 18-25", "reason": "gender, age"}]}
            return SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5", content=[SimpleNamespace(type="text", text=json.dumps(body))],
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=300, cache_read_input_tokens=0, cache_creation_input_tokens=0))

    from types import SimpleNamespace
    r = asyncio.run(JDImporter(SimpleNamespace(messages=FakeMessages())).parse(BAD_JD))
    assert sent["output_config"]["format"]["type"] == "json_schema" and "<job_description>" in sent["messages"][0]["content"]
    assert r["source"] == "claude" and r["template"]["title"] == "Sales Associate" and r["flagged"][0]["text"].startswith("Female")
    assert r["cost_usd"] > 0


def test_drafts_can_be_edited_until_they_become_jobs():
    c = client()
    from app.hr_agent.tools import build_registry
    reg = build_registry()
    ctx = ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    d = json.loads(asyncio.run(reg.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"]}, ctx)).content)["drafts"][0]

    listed = c.get("/hr/jd/drafts", headers=MGR).json()
    assert listed[0]["draft_id"] == d["draft_id"] and listed[0]["role_title"] == "Cashier" and not listed[0]["locked"]
    assert c.put(f"/hr/jd/drafts/{d['draft_id']}", json={"pay_band": "₹17,000"}, headers=MGR).status_code == 403
    bad = c.put(f"/hr/jd/drafts/{d['draft_id']}", json={"requirements": ["Speaks Kannada", "Girls preferred"]}, headers=REC)
    assert bad.status_code == 422
    ok = c.put(f"/hr/jd/drafts/{d['draft_id']}", json={"pay_band": "₹17,000-20,000 per month", "requirements": ["Speaks Kannada"]}, headers=REC).json()
    assert ok["warnings"] == [] and ok["requirements"] == ["Speaks Kannada"] and ok["edited_by"] == "rec_1"

    asyncio.run(reg.run_approved("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))
    r = c.put(f"/hr/jd/drafts/{d['draft_id']}", json={"pay_band": "₹1"}, headers=REC)
    assert r.status_code == 409 and "already job" in r.json()["detail"]


def test_pay_bands_become_annual_salary_for_naukri():
    from app.jd.pay import annual_range
    assert annual_range("₹18,000-22,000 per month") == (216000, 264000)
    assert annual_range("3.5 - 4.2 LPA") == (350000, 420000)
    assert annual_range("18k-22k per month") == (216000, 264000)
    assert annual_range("Sample: ₹18,000-22,000 per month") is None and annual_range("competitive") is None


def test_drafts_carry_naukri_fields_and_list_what_is_missing():
    from tests.helpers import connect_practice
    c = client()
    connect_practice(c)
    from app.hr_agent.tools import build_registry
    reg = build_registry()
    ctx = ToolContext(Actor("rec_1", Role.recruiter), c.app.state.services, c.app.state.approvals)
    d = json.loads(asyncio.run(reg.execute("draft_job_ad", {"role_template": "fashion_consultant", "store_ids": ["blr-hsr"],
                                                             "pay_band": "₹18,000-22,000 per month", "extra_key_skills": ["Kannada"]}, ctx)).content)["drafts"][0]
    assert d["salary_min_annual"] == 216000 and d["experience_min"] == 0 and d["experience_max"] == 3
    assert d["key_skills"][-1] == "Kannada" and d["industry"] == "Retail" and d["missing_fields"] == {}
    assert d["board_notes"]  # functional area and role still to match to Naukri's lists

    c.post("/hr/jd/templates", json=NEW_ROLE, headers=REC)  # no key skills
    d2 = json.loads(asyncio.run(reg.execute("draft_job_ad", {"role_template": "store_manager", "store_ids": ["blr-hsr"]}, ctx)).content)["drafts"][0]
    assert set(d2["missing_fields"]["naukri"]) == {"Key skills (comma-separated)", "Minimum salary (₹ a year)", "Maximum salary (₹ a year)"}

    ok = c.put(f"/hr/jd/drafts/{d2['draft_id']}", json={"key_skills": ["Store operations", "Team leadership"], "pay_band": "₹45,000-55,000 per month",
                                                        "experience_min": 3, "experience_max": 6, "vacancies": 2}, headers=REC).json()
    assert ok["missing_fields"] == {} and ok["salary_max_annual"] == 660000 and ok["vacancies"] == 2
    assert c.put(f"/hr/jd/drafts/{d2['draft_id']}", json={"experience_min": 5, "experience_max": 2}, headers=REC).status_code == 422


def test_template_experience_range_is_validated():
    r = client().post("/hr/jd/templates", json={**NEW_ROLE, "experience_min": 5, "experience_max": 1}, headers=REC)
    assert r.status_code == 422


def test_old_library_files_get_starter_board_fields():
    old = {"templates": {"cashier": {"id": "cashier", "title": "Cashier", "role_family": "store", "employment_type": "full_time",
                                     "summary": "Run billing, payments and returns.", "updated_by": "seed"}}}
    lib = JDLibrary(MemoryJsonStore(old))
    assert lib["cashier"]["key_skills"] == ["Billing", "POS", "Cash handling", "Customer service"]
