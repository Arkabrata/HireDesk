"""Everything the HR agent's tools reach, wired once at startup."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.connectors.base import ConnectorNotConfigured, HiringSystem, SourcingConnector
from app.connectors.resdex import FakeResdex, ResdexConnector
from pathlib import Path

from app.hiring.keka import KekaHireAdapter
from app.hiring.practice import NotConnectedHiringSystem, PracticeHiringSystem

from app.boards.connections import BoardConnections
from app.pipeline.scheduling import Scheduling
from app.pipeline.store import Pipeline
from app.data import seed
from app.jd.library import JDLibrary
from app.storage import JsonFileStore, JsonStore
from app.talent_pool.search import TalentPool


@dataclass
class Services:
    hiring: HiringSystem  # the active HRMS/ATS connector (Keka, greytHR, Workday, ...); see app/hiring/
    resdex: SourcingConnector | None
    talent_pool: TalentPool
    stores: list[dict[str, Any]]
    role_templates: JDLibrary
    boards: BoardConnections
    job_drafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    outreach_drafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    outbox: list[dict[str, Any]] = field(default_factory=list)  # handed to the candidate assistant
    pipeline: Pipeline | None = None
    scheduling: Scheduling | None = None
    mail: Any = None              # the active email connector (app/messaging/email.py), or None
    mail_name: str = "no mailbox"
    calendar: Any = None          # the active calendar connector (app/messaging/calendar.py), or None
    calendar_name: str = "no calendar"
    email_drafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    downloaded_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)  # licensed Resdex profiles
    hiring_id: str = "practice"     # which connector `hiring` is, for labels and draft records
    hiring_name: str = "practice hiring system"
    drafts_store: JsonStore | None = None  # job drafts and their postings survive restarts

    def persist(self) -> None:
        if self.drafts_store is not None:
            self.drafts_store.save(self.job_drafts)

    def store(self, store_id: str) -> dict[str, Any] | None:
        return next((s for s in self.stores if s["id"] == store_id), None)


def default_hiring(settings: Settings) -> tuple[HiringSystem, str, str]:
    """When no hiring system is active in Settings: Keka keys from .env, else practice in dev, else 'not connected'."""
    try:
        return (KekaHireAdapter(settings.keka_tenant, settings.keka_client_id, settings.keka_client_secret,
                                settings.keka_api_key, env=settings.keka_env), "keka", "Keka Hire")
    except ConnectorNotConfigured:
        if settings.use_fake_connectors:
            return PracticeHiringSystem(), "practice", "practice hiring system"
        return NotConnectedHiringSystem(), "none", "no hiring system"


def default_jd_store(settings: Settings) -> JsonStore:
    return JsonFileStore(Path(settings.data_dir) / "jd_library.json")


def default_drafts_store(settings: Settings) -> JsonStore:
    return JsonFileStore(Path(settings.data_dir) / "job_drafts.json")


def default_pipeline_stores(settings: Settings) -> tuple[JsonStore, JsonStore]:
    return (JsonFileStore(Path(settings.data_dir) / "pipeline.json"), JsonFileStore(Path(settings.data_dir) / "scheduling.json"))


def default_resdex(settings: Settings) -> tuple[SourcingConnector | None, str]:
    """Resdex when no key is saved in Settings: practice profiles in development, else RESDEX_* from the environment."""
    if settings.use_fake_connectors:
        return FakeResdex(), "practice"
    try:
        return ResdexConnector(settings.resdex_api_key, settings.resdex_base_url), "environment"
    except ConnectorNotConfigured:
        return None, "none"


def build_services(settings: Settings, boards: BoardConnections) -> Services:
    pipeline_store, scheduling_store = default_pipeline_stores(settings)
    drafts_store = default_drafts_store(settings)
    hiring, hiring_id, hiring_name = default_hiring(settings)
    resdex, _ = default_resdex(settings)
    return Services(
        hiring=hiring, hiring_id=hiring_id, hiring_name=hiring_name,
        resdex=resdex,
        talent_pool=TalentPool(seed.CANDIDATES, seed.AREAS),
        stores=seed.STORES,
        role_templates=JDLibrary(default_jd_store(settings)),
        boards=boards,
        pipeline=Pipeline(pipeline_store),
        scheduling=Scheduling(scheduling_store),
        job_drafts=drafts_store.load() or {},
        drafts_store=drafts_store,
    )
