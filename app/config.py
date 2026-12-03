"""Settings read from the environment. In GCP, secrets come from Secret Manager as env vars."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env_file(path: Path = ENV_FILE) -> None:
    """Read KEY=value lines from .env into the environment. Real environment variables win.
    In GCP, values come from Secret Manager as env vars and there is no .env file."""
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if value:
            os.environ.setdefault(key, value.strip("\"'"))


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "claude"  # claude | demo | offline
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"
    max_agent_steps: int = 12
    approval_wait_seconds: float = 1800  # how long an agent in a console run waits for a decision
    demo_delay_seconds: float = 1.2      # pacing for LLM_PROVIDER=demo so the console is watchable
    usd_to_inr: float = 88.0             # for showing model cost in rupees
    # DEV/TESTS ONLY: trust X-User-Id / X-User-Role headers instead of signing in. Never on for a shared server.
    dev_header_auth: bool = field(default_factory=lambda: _bool("DEV_HEADER_AUTH", False))
    # Public demo: scripted agents only, settings and users read-only, practice job boards connected.
    demo_mode: bool = field(default_factory=lambda: _bool("DEMO_MODE", False))
    # Signs session cookies so any server instance can check them (set it on multi-instance hosts such as Vercel).
    session_secret: str | None = None
    admin_email: str | None = None       # first HR admin, created on first start if there are no users
    admin_password: str | None = None
    use_fake_connectors: bool = True
    keka_env: str = "live"  # live | sandbox, for keys set in .env
    secrets_dir: str = str(ENV_FILE.parent / ".secrets")
    data_dir: str = str(ENV_FILE.parent / ".data")  # local JSON storage (JD library); Postgres in production  # local key store for keys saved from the console
    keka_tenant: str | None = None
    keka_client_id: str | None = None
    keka_client_secret: str | None = None
    keka_api_key: str | None = None
    resdex_api_key: str | None = None
    resdex_base_url: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        load_env_file()
        return cls(
            llm_provider=os.getenv("LLM_PROVIDER", "claude"),
            claude_model=os.getenv("CLAUDE_MODEL", "claude-opus-5-5"),
            claude_effort=os.getenv("CLAUDE_EFFORT", "medium"),
            max_agent_steps=int(os.getenv("MAX_AGENT_STEPS", "12")),
            approval_wait_seconds=float(os.getenv("APPROVAL_WAIT_SECONDS", "1800")),
            demo_delay_seconds=float(os.getenv("DEMO_DELAY_SECONDS", "1.2")),
            usd_to_inr=float(os.getenv("USD_TO_INR", "88")),
            session_secret=os.getenv("SESSION_SECRET") or None,
            admin_email=os.getenv("ADMIN_EMAIL") or None,
            admin_password=os.getenv("ADMIN_PASSWORD") or None,
            use_fake_connectors=_bool("USE_FAKE_CONNECTORS", True),
            keka_env=os.getenv("KEKA_ENV", "live"),
            secrets_dir=os.getenv("SECRETS_DIR", str(ENV_FILE.parent / ".secrets")),
            data_dir=os.getenv("DATA_DIR", str(ENV_FILE.parent / ".data")),
            keka_tenant=os.getenv("KEKA_TENANT") or None,
            keka_client_id=os.getenv("KEKA_CLIENT_ID") or None,
            keka_client_secret=os.getenv("KEKA_CLIENT_SECRET") or None,
            keka_api_key=os.getenv("KEKA_API_KEY") or None,
            resdex_api_key=os.getenv("RESDEX_API_KEY") or None,
            resdex_base_url=os.getenv("RESDEX_BASE_URL") or None,
        )
