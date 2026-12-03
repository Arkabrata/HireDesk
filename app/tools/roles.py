from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Role(str, Enum):
    store_manager = "store_manager"
    recruiter = "recruiter"
    hr_admin = "hr_admin"

    def at_least(self, other: "Role") -> bool:
        order = [Role.store_manager, Role.recruiter, Role.hr_admin]
        return order.index(self) >= order.index(other)


@dataclass(frozen=True)
class Actor:
    """The signed-in person the agent is acting for. Comes from SSO in production."""

    id: str
    role: Role
    store_ids: tuple[str, ...] = field(default_factory=tuple)
