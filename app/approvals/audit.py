"""Append-only audit trail. In-memory here; production writes the same events to Postgres."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class AuditEvent:
    at: datetime
    actor_id: str
    action: str
    detail: dict[str, Any] = field(default_factory=dict)


class AuditLog:
    def __init__(self) -> None:
        self._events: list[AuditEvent] = []

    def record(self, actor_id: str, action: str, **detail: Any) -> AuditEvent:
        event = AuditEvent(datetime.now(timezone.utc), actor_id, action, detail)
        self._events.append(event)
        return event

    def events(self) -> list[AuditEvent]:
        return list(self._events)
