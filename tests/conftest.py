import os

import pytest

# Tests never call a real model or vendor.
os.environ.setdefault("LLM_PROVIDER", "offline")
os.environ.setdefault("USE_FAKE_CONNECTORS", "true")
os.environ.setdefault("DEV_HEADER_AUTH", "true")  # most tests act as a user via headers; test_auth signs in for real


class NoNetworkClaude:
    """Stands in for ClaudeProvider in tests so nothing can reach the real API, even with a key in .env."""

    client = None
    model = "claude-opus-5-5"

    def __init__(self, *args, **kwargs):
        pass

    def ready(self):
        return False

    async def complete(self, **kwargs):
        raise AssertionError("A test tried to call the real Claude API. Pass provider= to create_app.")


class NoNetworkOpenAI(NoNetworkClaude):
    """Stands in for OpenAICompatProvider in tests for the same reason."""

    model = ""


@pytest.fixture(autouse=True)
def isolated_storage(monkeypatch):
    """Never read or write the real .secrets/ or .data/, and never call Claude, during tests."""
    from app import main
    from app.hr_agent import services
    from app.integrations.store import MemorySecretStore
    from app.storage import MemoryJsonStore

    monkeypatch.setattr(main, "default_secret_store", lambda settings: MemorySecretStore())
    monkeypatch.setattr(main, "default_user_store", lambda settings: MemoryJsonStore())
    monkeypatch.setattr(main, "default_board_stores", lambda settings: (MemoryJsonStore(), MemoryJsonStore()))
    monkeypatch.setattr(services, "default_jd_store", lambda settings: MemoryJsonStore())
    monkeypatch.setattr(services, "default_drafts_store", lambda settings: MemoryJsonStore())
    monkeypatch.setattr(services, "default_pipeline_stores", lambda settings: (MemoryJsonStore(), MemoryJsonStore()))
    monkeypatch.setattr(main, "ClaudeProvider", NoNetworkClaude)
    monkeypatch.setattr(main, "OpenAICompatProvider", NoNetworkOpenAI)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
