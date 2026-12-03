"""Other model providers through the OpenAI-compatible adapter. Every reply here is a fake HTTP response."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.integrations.store import MemorySecretStore
from app.llm.keys import LLMSettings
from app.llm.openai_compat import Block, OpenAICompatProvider, from_openai_response, to_openai_messages, to_openai_tools
from app.llm.pricing import usage_of
from app.llm.router import LLMRouter
from app.main import create_app

ADMIN = {"X-User-Id": "hr@example.com", "X-User-Role": "hr_admin"}
FAKE_KEY = "test-openai-key-" + "q" * 24  # not a real key


def test_history_and_tools_translate_to_chat_completions():
    tools = to_openai_tools([{"name": "list_stores", "description": "List stores", "input_schema": {"type": "object", "properties": {}}}])
    assert tools == [{"type": "function", "function": {"name": "list_stores", "description": "List stores",
                                                      "parameters": {"type": "object", "properties": {}}}}]
    msgs = to_openai_messages("Be brief.", [
        {"role": "user", "content": "Hire for HSR"},
        {"role": "assistant", "content": [Block(type="thinking", thinking="…"), Block(type="text", text="Checking stores."),
                                          Block(type="tool_use", id="c1", name="list_stores", input={"city": "Bengaluru"})]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "[]"},
                                     {"type": "tool_result", "tool_use_id": "c2", "content": "No such job", "is_error": True}]},
    ])
    assert msgs[0] == {"role": "system", "content": "Be brief."}
    assert msgs[2]["content"] == "Checking stores." and msgs[2]["tool_calls"][0]["function"] == {"name": "list_stores", "arguments": '{"city": "Bengaluru"}'}
    assert msgs[3] == {"role": "tool", "tool_call_id": "c1", "content": "[]"}
    assert msgs[4]["content"] == "Error: No such job"


def test_replies_translate_back_to_blocks_with_usage():
    r = from_openai_response({"model": "m1", "choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
        {"id": "x", "type": "function", "function": {"name": "list_stores", "arguments": '{"city":"Bengaluru"}'}},
        {"id": "y", "type": "function", "function": {"name": "search", "arguments": "{not json"}}]}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 400}}}, "m1", price=(1.0, 4.0))
    assert r.stop_reason == "tool_use" and [b.type for b in r.content] == ["tool_use", "tool_use"]
    assert r.content[0].input == {"city": "Bengaluru"} and "_unparsed_arguments" in r.content[1].input
    call = usage_of(r)
    assert (call.input_tokens, call.cache_read_tokens, call.output_tokens) == (600, 400, 50)
    assert call.cost_usd == pytest.approx((600 * 1 + 400 * 1 + 50 * 4) / 1e6)
    assert from_openai_response({"choices": [{"finish_reason": "length", "message": {"content": "cut"}}]}, "m").stop_reason == "max_tokens"
    assert from_openai_response({"choices": [{"finish_reason": "stop", "message": {"content": "Done"}}]}, "m").stop_reason == "end_turn"
    assert usage_of(from_openai_response({"choices": [{"message": {"content": "x"}}], "usage": {"prompt_tokens": 5}}, "m")).cost_usd is None


def mock_provider(replies, seen, base="https://api.example.com/v1", key=FAKE_KEY):
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "model-a"}, {"id": "models/model-b"}]})
        return httpx.Response(200, json=replies.pop(0))
    return OpenAICompatProvider(base, "model-a", key_source=lambda: key, label="Test AI", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_a_chat_runs_tools_through_another_provider():
    seen: list[httpx.Request] = []
    replies = [
        {"model": "model-a", "choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "list_stores", "arguments": "{}"}}]}}]},
        {"model": "model-a", "choices": [{"finish_reason": "stop", "message": {"content": "There are 5 stores."}}]},
    ]
    c = TestClient(create_app(Settings(use_fake_connectors=True, dev_header_auth=True), provider=mock_provider(replies, seen)))
    r = c.post("/hr/chat", json={"message": "Which stores do we have?"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["reply"] == "There are 5 stores."
    assert [t["tool"] for t in r.json()["tool_calls"]] == ["list_stores"]
    first, second = (json.loads(x.content) for x in seen)
    assert seen[0].headers["authorization"] == f"Bearer {FAKE_KEY}" and str(seen[0].url) == "https://api.example.com/v1/chat/completions"
    assert first["model"] == "model-a" and first["messages"][0]["role"] == "system" and first["tools"][0]["type"] == "function"
    tool_msg = next(m for m in second["messages"] if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "call_1" and "Saffron Street" in tool_msg["content"]


def test_provider_errors_read_plainly():
    def handler(req):
        return httpx.Response(401, json={"error": {"message": "bad key"}})
    p = OpenAICompatProvider("https://api.example.com/v1", "m", key_source=lambda: FAKE_KEY, label="Test AI",
                             http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    c = TestClient(create_app(Settings(use_fake_connectors=True, dev_header_auth=True), provider=p))
    r = c.post("/hr/chat", json={"message": "hi"}, headers=ADMIN)
    assert r.status_code == 502 and "rejected the API key" in r.json()["detail"]
    nokey = OpenAICompatProvider("https://api.example.com/v1", "m", key_source=lambda: None, label="Test AI")
    assert nokey.ready() is False and asyncio.run(nokey.check())["ok"] is False


def test_test_connection_checks_the_model_name():
    assert asyncio.run(mock_provider([], []).check())["ok"] is True
    p = mock_provider([], []); p.model = "model-b"
    assert asyncio.run(p.check())["ok"] is True  # Gemini lists ids as models/…
    p.model = "model-z"
    r = asyncio.run(p.check())
    assert r["ok"] is False and "isn't in its model list" in r["message"]


def test_router_follows_the_provider_chosen_in_settings():
    made = []
    def claude(model, effort, key_source):
        made.append(("claude", model, key_source())); return type("C", (), {"model": model, "client": "sdk", "ready": lambda s: True})()
    def openai(base, model, key_source, key_required, price, label):
        made.append(("openai", base, model, key_source(), price, label)); return type("O", (), {"model": model, "ready": lambda s: True})()
    llm = LLMSettings(MemorySecretStore())
    router = LLMRouter(llm, claude, openai)
    assert router.model == "claude-opus-5-5" and router.client == "sdk"
    llm.update({"provider": "gemini", "model": "gemini-x", "api_key": FAKE_KEY, "price_in": 1, "price_out": 2}, by="hr@example.com")
    assert router.model == "gemini-x" and router.client is None  # the JD importer falls back to its rule-based parser
    assert made[-1] == ("openai", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-x", FAKE_KEY, (1.0, 2.0), "Google Gemini")
    llm.update({"provider": "claude"}, by="hr@example.com")
    assert router.model == "claude-opus-5-5" and llm.key("gemini") == FAKE_KEY  # each provider keeps its own key


def test_switching_provider_in_settings_keeps_keys_write_only():
    secrets = MemorySecretStore()
    c = TestClient(create_app(Settings(use_fake_connectors=True, dev_header_auth=True, llm_provider="claude"), secret_store=secrets))
    v = c.get("/hr/settings/llm", headers=ADMIN).json()
    assert v["provider"] == "claude" and v["switchable"] and {p["id"] for p in v["providers"]} == {"claude", "openai", "gemini", "openai_compatible"}
    r = c.put("/hr/settings/llm", json={"provider": "openai", "model": "model-a", "api_key": FAKE_KEY}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["provider"] == "openai" and r.json()["model"] == "model-a" and r.json()["source"] == "settings"
    # Other OpenAI-compatible: an API address is required; plain http only for this computer.
    assert c.put("/hr/settings/llm", json={"provider": "openai_compatible", "model": "llama3"}, headers=ADMIN).status_code == 400
    assert c.put("/hr/settings/llm", json={"provider": "openai_compatible", "model": "llama3", "base_url": "http://203.0.113.5/v1"}, headers=ADMIN).status_code == 400
    r = c.put("/hr/settings/llm", json={"provider": "openai_compatible", "model": "llama3", "base_url": "http://localhost:11434/v1/"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["base_url"] == "http://localhost:11434/v1"
    assert c.put("/hr/settings/llm", json={"model": "has space"}, headers=ADMIN).status_code == 400
    assert secrets.get("llm.openai")["api_key"] == FAKE_KEY
    assert c.delete("/hr/settings/llm?provider_id=openai", headers=ADMIN).status_code == 200 and secrets.get("llm.openai") is None
    for body in (r.text, c.get("/hr/settings/llm", headers=ADMIN).text, c.get("/hr/audit", headers=ADMIN).text):
        assert FAKE_KEY not in body
