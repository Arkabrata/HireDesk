"""Interview settings: who interviews for each store, working hours and slot length. HR admins edit these in
Settings → Calendar. Times are India time (IST)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.data import seed
from app.storage import JsonStore


class Interviewer(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=120)
    store_ids: list[str] = Field(default_factory=list)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("Enter a valid email address")
        return v


class SchedulingIn(BaseModel):
    interviewers: list[Interviewer] = Field(default_factory=list, max_length=200)
    day_start: str = "10:00"
    day_end: str = "19:00"
    slot_minutes: int = Field(30, ge=15, le=120)

    @field_validator("day_start", "day_end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("Use 24-hour time like 10:00")
        return v


def _sample() -> dict[str, Any]:
    return SchedulingIn(interviewers=[Interviewer(name=f"Store manager, {s['area']}", email=f"manager.{s['id'].split('-')[-1]}@example.com",
                                                  store_ids=[s["id"]]) for s in seed.STORES]).model_dump()


class Scheduling:
    def __init__(self, store: JsonStore) -> None:
        self.store = store
        self.data = store.load() or _sample()

    def update(self, data: SchedulingIn) -> dict[str, Any]:
        if data.day_end <= data.day_start:
            raise ValueError("The day must end after it starts")
        known = {s["id"] for s in seed.STORES}
        for i in data.interviewers:
            unknown = [x for x in i.store_ids if x not in known]
            if unknown:
                raise ValueError(f"Unknown store(s) for {i.name}: {', '.join(unknown)}")
        self.data = data.model_dump()
        self.store.save(self.data)
        return self.data
