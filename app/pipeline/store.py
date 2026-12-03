"""The candidate pipeline: every candidate considered for a job, their stage, and what happened.

Stages move forward as the agents and recruiters act:
  sourced → reviewed → shortlisted (a person decides) → contacted → interested / declined / question
  → slots_offered → scheduled → interviewed;  not_proceeding (a person decides) can happen at any point.

Agents never move anyone to shortlisted or not_proceeding; only recruiters do, from the Pipeline tab.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.storage import JsonStore

STAGES = ["sourced", "reviewed", "shortlisted", "contacted", "question", "interested", "declined",
          "slots_offered", "scheduled", "interviewed", "not_proceeding"]
HUMAN_ONLY = {"shortlisted", "not_proceeding", "interviewed"}
STAGE_LABEL = {"sourced": "Sourced", "reviewed": "Reviewed", "shortlisted": "Shortlisted", "contacted": "Contacted",
               "question": "Asked a question", "interested": "Interested", "declined": "Declined",
               "slots_offered": "Slots offered", "scheduled": "Interview booked", "interviewed": "Interviewed",
               "not_proceeding": "Not proceeding"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Pipeline:
    def __init__(self, store: JsonStore) -> None:
        self.store = store
        self.data: dict[str, Any] = store.load() or {"jobs": {}, "inbox_cursor": None}

    def save(self) -> None:
        self.store.save(self.data)

    # ---- reading ----
    def job(self, job_ref: str) -> dict[str, Any]:
        return self.data["jobs"].setdefault(job_ref, {"candidates": {}})

    def get(self, job_ref: str, candidate_id: str) -> dict[str, Any]:
        c = self.data["jobs"].get(job_ref, {}).get("candidates", {}).get(candidate_id)
        if c is None:
            raise KeyError(f"{candidate_id} isn't in the pipeline for {job_ref}")
        return c

    def candidates(self, job_ref: str, stage: str | None = None) -> list[dict[str, Any]]:
        cs = list(self.data["jobs"].get(job_ref, {}).get("candidates", {}).values())
        return [c for c in cs if stage is None or c["stage"] == stage]

    def find_by_email(self, email: str) -> list[tuple[str, dict[str, Any]]]:
        email = (email or "").strip().lower()
        return [(ref, c) for ref, j in self.data["jobs"].items() for c in j["candidates"].values()
                if (c.get("email") or "").lower() == email]

    def counts(self, job_ref: str) -> dict[str, int]:
        out = {s: 0 for s in STAGES}
        for c in self.candidates(job_ref):
            out[c["stage"]] += 1
        return out

    # ---- changing ----
    def add(self, job_ref: str, person: dict[str, Any], source: str, by: str) -> tuple[dict[str, Any], bool]:
        cands = self.job(job_ref)["candidates"]
        if person["id"] in cands:
            return cands[person["id"]], False
        c = {"candidate_id": person["id"], "name": person.get("name", person["id"]), "email": person.get("email"),
             "phone": person.get("phone"), "source": source, "profile": person.get("profile", ""), "stage": "sourced",
             "history": [{"at": _now(), "stage": "sourced", "by": by, "note": f"from {source}"}],
             "review": None, "messages": [], "interview": None, "offered_slots": []}
        cands[person["id"]] = c
        self.save()
        return c, True

    def move(self, job_ref: str, candidate_id: str, stage: str, by: str, note: str = "", human: bool = False) -> dict[str, Any]:
        if stage not in STAGES:
            raise ValueError(f"Unknown stage {stage}")
        if stage in HUMAN_ONLY and not human:
            raise PermissionError(f"Only a recruiter can mark someone {STAGE_LABEL[stage].lower()}.")
        c = self.get(job_ref, candidate_id)
        c["stage"] = stage
        c["history"].append({"at": _now(), "stage": stage, "by": by, "note": note})
        self.save()
        return c

    def log_message(self, job_ref: str, candidate_id: str, direction: str, channel: str, subject: str, body: str,
                    message_id: str | None = None, by: str = "") -> None:
        c = self.get(job_ref, candidate_id)
        c["messages"].append({"at": _now(), "direction": direction, "channel": channel, "subject": subject,
                              "body": body, "message_id": message_id, "by": by})
        self.save()
