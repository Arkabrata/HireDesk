"""Practice hiring system (sample data in memory) and the stand-in used when nothing is connected."""

from __future__ import annotations

import uuid
from typing import Any

from app.hiring.base import ALL_CAPABILITIES, ConnectorSpec


class PracticeHiringSystem:
    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.candidates: list[dict[str, Any]] = []

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:8]}"
        fields = {k: v for k, v in draft.items() if k != "boards"}
        # A new job is live nowhere until publish_job is approved; the draft's boards are only a request.
        self.jobs[job_id] = {**fields, "requested_boards": draft.get("boards", []), "id": job_id, "status": "open", "boards": [], "applies": {}}
        return {"job_id": job_id, "status": "open"}

    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]:
        job = self._job(job_id)
        job["boards"] = sorted(set(job["boards"]) | set(boards))
        for b in boards:
            job["applies"].setdefault(b, 0)
        return {"job_id": job_id, "live_on": job["boards"]}

    async def close_job(self, job_id: str) -> dict[str, Any]:
        job = self._job(job_id)
        job["status"], job["boards"] = "closed", []
        return {"job_id": job_id, "status": "closed"}

    async def list_jobs(self) -> list[dict[str, Any]]:
        return list(self.jobs.values())

    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]:
        job = self._job(job_id)
        job["applies"][source] = job["applies"].get(source, 0) + 1
        record = {"job_id": job_id, "candidate_id": candidate["id"], "source": source}
        self.candidates.append(record)
        return record

    async def test_connection(self) -> dict[str, Any]:
        return {"message": f"Practice system ready ({len(self.jobs)} job(s) this session)."}

    def _job(self, job_id: str) -> dict[str, Any]:
        from app.tools.registry import ToolError

        if job_id not in self.jobs:
            raise ToolError(f"No job {job_id} in the practice hiring system")
        return self.jobs[job_id]


class NotConnectedHiringSystem:
    """Used when no hiring system is active and fakes are off: every call explains how to connect one."""

    MESSAGE = "No hiring system is connected. An HR admin can connect Keka, greytHR, Workday or another HRMS in the console under Settings."

    def _fail(self, *args: Any, **kwargs: Any) -> Any:
        from app.tools.registry import ToolError

        raise ToolError(self.MESSAGE)

    async def create_job(self, draft: dict[str, Any]) -> dict[str, Any]: return self._fail()
    async def publish_job(self, job_id: str, boards: list[str]) -> dict[str, Any]: return self._fail()
    async def close_job(self, job_id: str) -> dict[str, Any]: return self._fail()
    async def list_jobs(self) -> list[dict[str, Any]]: return self._fail()
    async def add_candidate(self, job_id: str, candidate: dict[str, Any], source: str) -> dict[str, Any]: return self._fail()


SPEC = ConnectorSpec(
    id="practice", name="Practice", description="Sample hiring system with no keys. Jobs and candidates live in memory until the server restarts.",
    fields=(), factory=lambda values, http: PracticeHiringSystem(), capabilities=frozenset(ALL_CAPABILITIES),
    setup_steps=("Nothing to set up. Use it to try the agents before connecting your real HRMS.",),
)
