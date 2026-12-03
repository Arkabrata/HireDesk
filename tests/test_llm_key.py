"""The Claude key is entered in Settings, never kept in the repository, and never shown back."""

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.integrations.store import MemorySecretStore
from app.llm.gateway import ClaudeProvider, MissingKeyError
from app.llm.keys import LLMKeySettings
from app.main import create_app

ADMIN = {"X-User-Id": "hr@example.com", "X-User-Role": "hr_admin"}
FAKE_KEY = "sk-ant-test-" + "x" * 40  # not a real key


class FakeModels:
    def __init__(self, error=None):
        self.error = error

    async def retrieve(self, model):
        if self.error:
            raise self.error
        return SimpleNamespace(id=model, display_name="Claude Opus 5.5")


def _status_error(cls, code):
    req = httpx.Request("GET", "https://api.anthropic.com/v1/models/x")
    return cls("no", response=httpx.Response(code, request=req), body=None)


def client_with(provider, secrets=None):
    s = Settings(use_fake_connectors=True, dev_header_auth=True, llm_provider="claude")
    return TestClient(create_app(s, provider=provider, secret_store=secrets or MemorySecretStore()))


def test_a_saved_key_is_used_and_never_shown_back_or_audited():
    secrets = MemorySecretStore()
    keys = LLMKeySettings(secrets)
    provider = ClaudeProvider(key_source=keys.key)
    c = client_with(provider, secrets)

    v = c.get("/hr/settings/llm", headers=ADMIN).json()
    assert v["saved"] is False and v["ready"] is False and v["uses_key"] is True
    assert c.get("/hr/system", headers=ADMIN).json()["llm_ready"] is False

    r = c.put("/hr/settings/llm", json={"api_key": f"  {FAKE_KEY} "}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["saved"] and r.json()["source"] == "settings" and r.json()["ready"]
    assert secrets.get("llm.anthropic")["api_key"] == FAKE_KEY
    assert provider.client.api_key == FAKE_KEY  # the agents use it straight away, no restart
    for body in (r.text, c.get("/hr/settings/llm", headers=ADMIN).text, c.get("/hr/audit", headers=ADMIN).text):
        assert FAKE_KEY not in body and "sk-ant" not in body

    assert c.put("/hr/settings/llm", json={"api_key": "not a key"}, headers=ADMIN).status_code == 400
    r = c.delete("/hr/settings/llm", headers=ADMIN)
    assert r.json()["saved"] is False and r.json()["ready"] is False


def test_only_hr_admins_see_or_change_the_key():
    c = client_with(ClaudeProvider(key_source=lambda: None))
    rec = {"X-User-Id": "r@example.com", "X-User-Role": "recruiter"}
    assert c.get("/hr/settings/llm", headers=rec).status_code == 403
    assert c.put("/hr/settings/llm", json={"api_key": FAKE_KEY}, headers=rec).status_code == 403


def test_environment_key_is_the_fallback(monkeypatch):
    keys = LLMKeySettings(MemorySecretStore())
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    assert keys.key() == FAKE_KEY and keys.source() == "environment"
    keys.save("sk-ant-other-" + "y" * 40, by="hr@example.com")
    assert keys.key().startswith("sk-ant-other-") and keys.source() == "settings"


def test_without_a_key_a_run_says_how_to_add_one():
    provider = ClaudeProvider(key_source=lambda: None)
    if provider.ready():  # this machine has its own Anthropic sign-in; don't risk a real call
        pytest.skip("an Anthropic sign-in is present on this machine")
    c = client_with(provider)
    r = c.post("/hr/chat", json={"message": "Weekly status"}, headers=ADMIN)
    assert r.status_code == 503 and "Settings → AI model" in r.json()["detail"]
    with pytest.raises(MissingKeyError):
        asyncio.run(provider.complete(system="", tools=[], messages=[]))


@pytest.mark.parametrize("error, ok, words", [
    (None, True, "Connected"),
    (_status_error(anthropic.AuthenticationError, 401), False, "rejected this key"),
    (_status_error(anthropic.NotFoundError, 404), False, "wasn't found"),
])
def test_test_connection_checks_the_key_without_spending_tokens(error, ok, words):
    fake = SimpleNamespace(models=FakeModels(error))
    c = client_with(ClaudeProvider(client=fake))
    r = c.post("/hr/settings/llm/test", headers=ADMIN).json()
    assert r["ok"] is ok and words in r["message"]


def test_first_admin_is_created_from_the_sign_in_page_once():
    s = Settings(use_fake_connectors=True, dev_header_auth=False)
    c = TestClient(create_app(s), follow_redirects=False)
    assert c.get("/auth/setup").json() == {"needs_setup": True, "allowed": True}
    assert c.post("/auth/setup", json={"email": "hr@example.com", "password": "short"}).status_code == 400
    r = c.post("/auth/setup", json={"email": "hr@example.com", "name": "Priya", "password": "a-long-passphrase"})
    assert r.status_code == 201 and r.json()["user"]["role"] == "hr_admin"
    assert c.get("/console").status_code == 200  # signed in
    assert c.get("/auth/setup").json()["needs_setup"] is False
    assert c.post("/auth/setup", json={"email": "x@example.com", "password": "another-passphrase"}).status_code == 409


def test_first_admin_cannot_be_claimed_from_another_machine():
    s = Settings(use_fake_connectors=True, dev_header_auth=False)
    c = TestClient(create_app(s), client=("203.0.113.9", 5000))
    assert c.get("/auth/setup").json() == {"needs_setup": True, "allowed": False}
    assert c.post("/auth/setup", json={"email": "hr@example.com", "password": "a-long-passphrase"}).status_code == 403


ROOT = Path(__file__).resolve().parent.parent
NOT_PUBLISHED = {".venv", ".env", ".secrets", ".data", ".pytest_cache", "__pycache__"}


def test_the_repository_holds_no_api_keys():
    """Guard for open source: no real-looking Anthropic key in any file that would be published."""
    pattern = re.compile(r"sk-ant-(?:api|admin)\d\d-[A-Za-z0-9_-]{20,}")
    for path in ROOT.rglob("*"):
        if path.is_file() and not NOT_PUBLISHED.intersection(path.relative_to(ROOT).parts):
            text = path.read_text(errors="ignore")
            assert not pattern.search(text), f"{path.relative_to(ROOT)} contains what looks like an API key"


RDX_KEY = "rdx-test-" + "z" * 30  # not a real key


def test_resdex_key_is_entered_in_settings_used_at_once_and_never_shown_back():
    from app.connectors.resdex import FakeResdex, ResdexConnector

    secrets = MemorySecretStore()
    s = Settings(use_fake_connectors=True, dev_header_auth=True, llm_provider="offline")
    app = create_app(s, secret_store=secrets)
    c = TestClient(app)
    assert isinstance(app.state.services.resdex, FakeResdex)
    assert c.get("/hr/settings/resdex", headers=ADMIN).json()["in_use"] == "practice"
    assert c.post("/hr/settings/resdex/test", headers=ADMIN).json()["ok"] is True

    assert c.put("/hr/settings/resdex", json={"api_key": RDX_KEY, "base_url": "http://plain"}, headers=ADMIN).status_code == 400
    r = c.put("/hr/settings/resdex", json={"api_key": RDX_KEY, "base_url": "https://partner.example.com/resdex/"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["in_use"] == "settings" and r.json()["base_url"] == "https://partner.example.com/resdex"
    assert isinstance(app.state.services.resdex, ResdexConnector) and app.state.services.resdex.api_key == RDX_KEY

    # A blank key keeps the saved one when only the address changes.
    c.put("/hr/settings/resdex", json={"api_key": "", "base_url": "https://partner2.example.com"}, headers=ADMIN)
    assert secrets.get("sourcing.resdex")["api_key"] == RDX_KEY

    t = c.post("/hr/settings/resdex/test", headers=ADMIN).json()
    assert t["ok"] is False and "can't search Resdex yet" in t["message"]
    for body in (r.text, t["message"], c.get("/hr/settings/resdex", headers=ADMIN).text, c.get("/hr/audit", headers=ADMIN).text):
        assert RDX_KEY not in body

    assert c.delete("/hr/settings/resdex", headers=ADMIN).json()["in_use"] == "practice"
    assert isinstance(app.state.services.resdex, FakeResdex)
    assert c.put("/hr/settings/resdex", json={"api_key": RDX_KEY, "base_url": "https://x.example.com"},
                 headers={"X-User-Id": "r@example.com", "X-User-Role": "recruiter"}).status_code == 403


def test_a_saved_resdex_key_is_loaded_on_restart():
    from app.connectors.resdex import ResdexConnector

    secrets = MemorySecretStore()
    s = Settings(use_fake_connectors=False, dev_header_auth=True, llm_provider="offline")
    first = TestClient(create_app(s, secret_store=secrets))
    assert first.get("/hr/settings/resdex", headers=ADMIN).json()["in_use"] == "none"
    first.put("/hr/settings/resdex", json={"api_key": RDX_KEY, "base_url": "https://partner.example.com"}, headers=ADMIN)
    again = create_app(s, secret_store=secrets)
    assert isinstance(again.state.services.resdex, ResdexConnector)
