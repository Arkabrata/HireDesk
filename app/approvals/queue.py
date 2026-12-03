"""Approval queue: every outward action waits here until a person with the right role says yes."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.approvals.audit import AuditLog
from app.tools.roles import Actor, Role


class ApprovalStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    failed = "failed"


class ApprovalError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class PendingAction:
    id: str
    tool_name: str
    args: dict[str, Any]
    summary: str
    approver_role: Role
    requested_by: str
    created_at: datetime
    status: ApprovalStatus = ApprovalStatus.pending
    decided_by: str | None = None
    decided_at: datetime | None = None
    result: Any = None
    error: str | None = None
    note: str | None = None
    detail: str | None = None  # what the approver needs to see: titles, recipients, message text


@dataclass
class ApprovalQueue:
    audit: AuditLog
    _items: dict[str, PendingAction] = field(default_factory=dict)
    _decided: dict[str, asyncio.Event] = field(default_factory=dict)
    _origin: dict[str, tuple[Any, str]] = field(default_factory=dict)  # approval id -> (run, agent) that asked

    def submit(self, tool_name: str, args: dict[str, Any], summary: str, approver_role: Role, requested_by: Actor,
               run: Any = None, agent: str = "hr_agent", detail: str | None = None) -> PendingAction:
        action = PendingAction(
            id=f"apr_{uuid.uuid4().hex[:10]}",
            tool_name=tool_name,
            args=args,
            summary=summary,
            approver_role=approver_role,
            requested_by=requested_by.id,
            created_at=datetime.now(timezone.utc),
            detail=detail,
        )
        self._items[action.id] = action
        self._decided[action.id] = asyncio.Event()
        self._origin[action.id] = (run, agent)
        self.audit.record(requested_by.id, "approval.requested", approval_id=action.id, tool=tool_name, args=args)
        return action

    def get(self, approval_id: str) -> PendingAction:
        try:
            return self._items[approval_id]
        except KeyError:
            raise ApprovalError(f"No approval {approval_id}", 404) from None

    def list(self, status: ApprovalStatus | None = None) -> list[PendingAction]:
        items = sorted(self._items.values(), key=lambda a: a.created_at, reverse=True)
        return [a for a in items if status is None or a.status == status]

    def claim(self, approval_id: str, approver: Actor) -> PendingAction:
        """Check the approver may decide this action; the caller then runs it and calls `settle`."""
        action = self.get(approval_id)
        if action.status != ApprovalStatus.pending:
            raise ApprovalError(f"Approval {approval_id} is already {action.status.value}", 409)
        if not approver.role.at_least(action.approver_role):
            raise ApprovalError(f"Needs role {action.approver_role.value} or above to approve this", 403)
        return action

    def settle(self, action: PendingAction, approver: Actor, *, result: Any = None, error: str | None = None) -> PendingAction:
        action.decided_by = approver.id
        action.decided_at = datetime.now(timezone.utc)
        action.status = ApprovalStatus.failed if error else ApprovalStatus.approved
        action.result, action.error = result, error
        self.audit.record(approver.id, f"approval.{action.status.value}", approval_id=action.id, tool=action.tool_name, error=error)
        self._decided[action.id].set()
        return action

    def reject(self, approval_id: str, approver: Actor, reason: str | None = None) -> PendingAction:
        action = self.claim(approval_id, approver)
        action.status = ApprovalStatus.rejected
        action.decided_by, action.decided_at, action.note = approver.id, datetime.now(timezone.utc), reason
        self.audit.record(approver.id, "approval.rejected", approval_id=action.id, tool=action.tool_name, reason=reason)
        self._decided[action.id].set()
        return action

    def origin(self, approval_id: str) -> tuple[Any, str]:
        """The run and agent that asked, so the approved action reports into the same live stream."""
        return self._origin.get(approval_id, (None, "hr_agent"))

    async def wait(self, approval_id: str, timeout: float) -> PendingAction:
        """Wait until someone decides. The approve endpoint runs the action; the waiter just reads the outcome."""
        try:
            await asyncio.wait_for(self._decided[approval_id].wait(), timeout)
        except asyncio.TimeoutError:
            pass
        return self.get(approval_id)
