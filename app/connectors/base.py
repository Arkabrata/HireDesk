"""Connector contracts. Every job board and sourcing system sits behind these, never behind a login page."""

from __future__ import annotations

from typing import Any, Protocol


class ConnectorNotConfigured(Exception):
    """The vendor has not granted API access yet (missing key or contract)."""


class VendorActionUnsupported(Exception):
    """The vendor API cannot do this; a person must finish it in the vendor UI."""

    def __init__(self, message: str, deep_link: str | None = None) -> None:
        super().__init__(message)
        self.deep_link = deep_link


class HiringSystem(Protocol):
    """The hiring system of record (Keka, greytHR, Workday, ...). Connectors live in app/hiring/."""

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]: ...
    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]: ...
    async def close_job(self, job_id: str) -> dict[str, Any]: ...
    async def list_jobs(self) -> list[dict[str, Any]]: ...
    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]: ...


class SourcingConnector(Protocol):
    """A licensed candidate database such as Naukri Resdex."""

    async def search(self, filters: dict[str, Any], keywords: list[str]) -> list[dict[str, Any]]: ...
    async def download_profile(self, profile_id: str) -> dict[str, Any]: ...
    def quota_left(self) -> int | None: ...
