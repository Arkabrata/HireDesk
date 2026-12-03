import asyncio
import json

import pytest

from app.approvals.audit import AuditLog
from app.approvals.queue import ApprovalError, ApprovalQueue, ApprovalStatus
from app.config import Settings
from app.hr_agent.services import build_services
from app.hr_agent.tools import build_registry
from app.tools.registry import ToolContext, ToolError
from app.tools.roles import Actor, Role

RECRUITER = Actor("rec_1", Role.recruiter)
ADMIN = Actor("admin_1", Role.hr_admin)
MANAGER = Actor("mgr_1", Role.store_manager, ("blr-koramangala",))


@pytest.fixture
def env():
    from app.boards.connections import BoardConnections
    from app.integrations.store import MemorySecretStore
    from app.storage import MemoryJsonStore
    from tests.helpers import practice_boards
    services = build_services(Settings(use_fake_connectors=True), BoardConnections(MemorySecretStore(), MemoryJsonStore(), MemoryJsonStore()))
    practice_boards(services)
    approvals = ApprovalQueue(AuditLog())
    return build_registry(), services, approvals


def run(coro):
    return asyncio.run(coro)


def test_invalid_arguments_come_back_as_tool_errors(env):
    registry, services, approvals = env
    out = run(registry.execute("draft_job_ad", {"role_template": "astronaut", "store_ids": []}, ToolContext(RECRUITER, services, approvals)))
    assert out.is_error and "invalid arguments" in out.content


def test_role_gate_on_tools(env):
    registry, services, approvals = env
    out = run(registry.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"]}, ToolContext(MANAGER, services, approvals)))
    assert out.is_error and "recruiter" in out.content


def test_protected_trait_search_is_blocked(env):
    registry, services, approvals = env
    out = run(registry.execute("search_talent_pool", {"filters": {"city": "Bengaluru"}, "query": "young women only"}, ToolContext(RECRUITER, services, approvals)))
    assert out.is_error and "Blocked" in out.content


def test_post_flow_needs_approvals_and_admin_for_publish(env):
    registry, services, approvals = env
    ctx = ToolContext(RECRUITER, services, approvals)

    drafts = json.loads(run(registry.execute("draft_job_ad", {"role_template": "fashion_consultant", "store_ids": ["blr-indiranagar", "blr-koramangala"], "pay_band": "₹18,000-22,000 per month"}, ctx)).content)["drafts"]
    assert len(drafts) == 2 and all(d["missing_fields"] == {} and d["warnings"] == [] for d in drafts)

    pending = run(registry.execute("create_jobs", {"draft_ids": [d["draft_id"] for d in drafts]}, ctx))
    assert pending.approval_id and services.hiring.jobs == {}  # nothing created yet

    action = approvals.claim(pending.approval_id, RECRUITER)
    created = run(registry.run_approved(action.tool_name, action.args, ctx))
    approvals.settle(action, RECRUITER, result=created)
    job_ids = [j["job_id"] for j in created["jobs"]]
    assert len(job_ids) == 2 and all(services.hiring.jobs[j]["boards"] == [] for j in job_ids)  # live nowhere yet

    pub = run(registry.execute("publish_jobs", {"job_ids": job_ids, "boards": ["naukri", "linkedin"]}, ctx))
    with pytest.raises(ApprovalError) as e:
        approvals.claim(pub.approval_id, RECRUITER)
    assert e.value.status_code == 403

    action = approvals.claim(pub.approval_id, ADMIN)
    result = run(registry.run_approved(action.tool_name, action.args, ToolContext(ADMIN, services, approvals)))
    approvals.settle(action, ADMIN, result=result)
    assert [j["live_on"] for j in result["jobs"]] == [["linkedin", "naukri"]] * 2
    assert approvals.get(pub.approval_id).status == ApprovalStatus.approved
    assert [e.action for e in approvals.audit.events()].count("approval.approved") == 2


def test_resdex_search_hides_contact_details(env):
    registry, services, approvals = env
    out = json.loads(run(registry.execute("search_resdex", {"filters": {"city": "Bengaluru", "languages": ["Kannada"]}}, ToolContext(RECRUITER, services, approvals))).content)
    assert out["count"] == 2
    assert all("phone" not in p and "name" not in p for p in out["previews"])


def test_linkedin_search_string(env):
    registry, services, approvals = env
    out = json.loads(run(registry.execute("build_linkedin_search", {"role_template": "cashier", "location": "Bengaluru", "skills": ["billing", "POS"]}, ToolContext(RECRUITER, services, approvals))).content)
    assert out["keywords"] == '(cashier OR "billing executive" OR "retail cashier") AND (billing OR POS)'


def test_tool_schemas_are_self_contained():
    text = json.dumps(build_registry().schemas())
    assert "$ref" not in text and "$defs" not in text


def test_plain_text_results_are_not_json_quoted():
    from app.tools.registry import _dump
    assert _dump("Posting report:\nok") == "Posting report:\nok"
    assert _dump({"a": 1}) == '{"a": 1}'


def test_placeholder_pay_blocks_creation_until_draft_is_updated(env):
    registry, services, approvals = env
    ctx = ToolContext(RECRUITER, services, approvals, approval_wait=0)
    drafts = json.loads(run(registry.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"],
                                                              "extra_requirements": ["Speaks Kannada"]}, ctx)).content)["drafts"]
    d = drafts[0]
    assert d["warnings"] and "Speaks Kannada" in d["requirements"]

    pending = run(registry.execute("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))
    action = approvals.claim(pending.approval_id, RECRUITER)
    with pytest.raises(ToolError, match="placeholder"):
        run(registry.run_approved(action.tool_name, action.args, ctx))

    upd = json.loads(run(registry.execute("update_job_draft", {"draft_ids": [d["draft_id"]], "pay_band": "₹17,000-20,000 per month",
                                                               "add_requirements": ["Available for evening shifts"]}, ctx)).content)["drafts"][0]
    assert upd["warnings"] == [] and upd["pay_band"].startswith("₹17,000") and "Available for evening shifts" in upd["requirements"]
    assert run(registry.run_approved("create_jobs", {"draft_ids": [d["draft_id"]]}, ctx))["jobs"][0]["status"] == "open"


def test_update_draft_blocks_protected_traits(env):
    registry, services, approvals = env
    ctx = ToolContext(RECRUITER, services, approvals)
    d = json.loads(run(registry.execute("draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"]}, ctx)).content)["drafts"][0]
    out = run(registry.execute("update_job_draft", {"draft_ids": [d["draft_id"]], "add_requirements": ["Female candidates only"]}, ctx))
    assert out.is_error and "gender" in out.content
