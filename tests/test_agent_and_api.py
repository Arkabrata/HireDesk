from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.fake import ScriptedProvider, message, text, tool_use
from app.main import create_app

REC = {"X-User-Id": "rec_1", "X-User-Role": "recruiter"}
ADMIN = {"X-User-Id": "admin_1", "X-User-Role": "hr_admin"}


def make(responses):
    from tests.helpers import connect_practice
    provider = ScriptedProvider(responses)
    client = TestClient(create_app(Settings(use_fake_connectors=True), provider=provider))
    connect_practice(client)
    return client, provider


def test_search_turn_sends_tool_result_back_to_model():
    client, provider = make([
        message(tool_use("tu_1", "search_talent_pool", {"filters": {"city": "Bengaluru", "near_area": "Koramangala", "languages": ["Kannada"]}})),
        message(text("Found 2 candidates near Koramangala who speak Kannada.")),
    ])
    r = client.post("/hr/chat", json={"message": "Kannada speakers near Koramangala"}, headers=REC).json()
    assert r["reply"].startswith("Found 2")
    second = provider.requests[1]["messages"]
    tool_result = second[-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "tu_1"
    assert "cand_001" in tool_result["content"]
    assert provider.requests[0]["tools"] and "fairness" in provider.requests[0]["system"].lower()


def test_publish_waits_for_admin_over_http():
    client, provider = make([
        message(tool_use("tu_1", "draft_job_ad", {"role_template": "cashier", "store_ids": ["blr-hsr"], "pay_band": "₹17,000-20,000 per month"})),
        message(text("Here is the draft.")),
    ])
    client.post("/hr/chat", json={"message": "Cashier ad for HSR"}, headers=REC)
    draft_id = next(iter(client.app.state.services.job_drafts))

    provider.responses += [message(tool_use("tu_2", "create_jobs", {"draft_ids": [draft_id]})), message(text("Waiting for your approval."))]
    r = client.post("/hr/chat", json={"message": "Looks good, create it"}, headers=REC).json()
    approval_id = r["pending_approvals"][0]

    approved = client.post(f"/hr/approvals/{approval_id}/approve", headers=REC).json()
    assert approved["status"] == "approved"
    job_id = approved["result"]["jobs"][0]["job_id"]

    provider.responses += [message(tool_use("tu_3", "publish_jobs", {"job_ids": [job_id], "boards": ["naukri", "indeed"]})), message(text("Needs an HR admin."))]
    r = client.post("/hr/chat", json={"message": "Publish to Naukri and Indeed"}, headers=REC).json()
    publish_id = r["pending_approvals"][0]

    assert client.post(f"/hr/approvals/{publish_id}/approve", headers=REC).status_code == 403
    assert client.post(f"/hr/approvals/{publish_id}/approve", headers=ADMIN).json()["result"]["jobs"][0]["live_on"] == ["indeed", "naukri"]
    assert client.get("/hr/audit", headers=REC).status_code == 403
    assert len(client.get("/hr/audit", headers=ADMIN).json()) >= 6


def test_refusal_returns_safe_reply():
    client, _ = make([message(text(""), stop_reason="refusal")])
    r = client.post("/hr/chat", json={"message": "..."}, headers=REC).json()
    assert r["stop_reason"] == "refusal" and "can't help" in r["reply"]


def test_truncated_tool_call_is_dropped_from_history():
    client, provider = make([
        message(text("Let me"), tool_use("tu_1", "list_stores", {}), stop_reason="max_tokens"),
        message(text("Hello again")),
    ])
    client.post("/hr/chat", json={"message": "hi", "session_id": "s1"}, headers=REC)
    client.post("/hr/chat", json={"message": "again", "session_id": "s1"}, headers=REC)
    roles = [m["role"] for m in provider.requests[1]["messages"]]
    assert roles == ["user", "user"]  # the cut-off assistant turn with a dangling tool_use was removed
