"""The JD library: role templates HR manages from the console. Every job ad the agents draft starts from one.

Templates are archived, never deleted, so drafts and jobs made from them keep their history.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterator, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.data import seed
from app.guards.fairness import protected_traits_in
from app.storage import JsonStore

RoleFamily = Literal["store", "warehouse", "corporate"]
EmploymentType = Literal["full_time", "part_time", "contract", "internship"]
WorkMode = Literal["in_office", "remote", "hybrid"]
SEED_BOARD_FIELDS = {  # sample values; HR should check them against Naukri's lists
    "fashion_consultant": {"key_skills": ["Retail sales", "Customer service", "Fashion styling", "Upselling"], "experience_min": 0, "experience_max": 3, "education": "12th pass"},
    "cashier": {"key_skills": ["Billing", "POS", "Cash handling", "Customer service"], "experience_min": 0, "experience_max": 2, "education": "12th pass"},
    "visual_merchandiser": {"key_skills": ["Visual merchandising", "Window display", "Styling", "Planograms"], "experience_min": 1, "experience_max": 4, "education": "Any graduate"},
    "picker_packer": {"key_skills": ["Order picking", "Packing", "Inventory", "Handheld scanner"], "experience_min": 0, "experience_max": 2, "education": "10th pass"},
}
SEED_SEARCH_TITLES = {
    "fashion_consultant": ["fashion consultant", "retail sales associate", "fashion advisor", "sales executive"],
    "cashier": ["cashier", "billing executive", "retail cashier"],
    "visual_merchandiser": ["visual merchandiser", "VM executive", "display designer"],
    "picker_packer": ["picker", "packer", "warehouse associate", "fulfilment associate"],
}


def _lines(v: list[str]) -> list[str]:
    return [re.sub(r"^\s*([-•*·]|\d+[.)])\s*", "", x).strip() for x in v if x and x.strip()]


class RoleTemplateIn(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    role_family: RoleFamily = "store"
    employment_type: EmploymentType = "full_time"
    summary: str = Field(min_length=10, max_length=1200)
    responsibilities: list[str] = Field(default_factory=list, max_length=20)
    requirements: list[str] = Field(default_factory=list, max_length=20)
    default_pay_band: str = Field("", max_length=80, description="Blank: each job must be given a pay band")
    search_titles: list[str] = Field(default_factory=list, max_length=10, description="Job titles for LinkedIn and Resdex searches")
    # Job-board fields (Naukri, iimjobs, Hirist via Zwayam Amplify). Picklist fields are free text until Naukri's lists are loaded.
    key_skills: list[str] = Field(default_factory=list, max_length=15)
    experience_min: int = Field(0, ge=0, le=30, description="Years")
    experience_max: int = Field(3, ge=0, le=40, description="Years")
    industry: str = Field("Retail", max_length=80)
    functional_area: str = Field("", max_length=80)
    naukri_role: str = Field("", max_length=80)
    work_mode: WorkMode = "in_office"
    education: str = Field("", max_length=80)

    @model_validator(mode="after")
    def _exp(self) -> "RoleTemplateIn":
        if self.experience_max < self.experience_min:
            raise ValueError("Maximum experience must be at least the minimum")
        return self

    @field_validator("title", "summary", "default_pay_band", "industry", "functional_area", "naukri_role", "education")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())

    @field_validator("responsibilities", "requirements", "search_titles", "key_skills")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return _lines(v)


class RoleTemplate(RoleTemplateIn):
    id: str
    archived: bool = False
    updated_by: str | None = None
    updated_at: str | None = None


class FairnessIssue(BaseModel):
    field: str
    text: str
    traits: list[str]


class JDFairnessError(ValueError):
    def __init__(self, issues: list[FairnessIssue]) -> None:
        super().__init__("Some lines refer to protected traits")
        self.issues = issues


def fairness_issues(t: RoleTemplateIn | dict[str, Any]) -> list[FairnessIssue]:
    d = t.model_dump() if isinstance(t, BaseModel) else t
    issues = []
    for field in ("title", "summary", "responsibilities", "requirements", "key_skills", "education"):
        values = d.get(field) or []
        for text in [values] if isinstance(values, str) else values:
            traits = protected_traits_in(text)
            if traits:
                issues.append(FairnessIssue(field=field, text=text, traits=traits))
    return issues


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "role"


class JDLibrary:
    """Also behaves like a read-only mapping of template id -> dict, which is how the agents' tools use it."""

    def __init__(self, store: JsonStore) -> None:
        self.store = store
        data = store.load()
        if data is None:
            data = {"templates": {k: {**v, **SEED_BOARD_FIELDS.get(k, {}), "id": k, "search_titles": SEED_SEARCH_TITLES.get(k, []),
                                      "default_pay_band": v.get("default_pay_band", ""), "updated_by": "seed"}
                                  for k, v in seed.ROLE_TEMPLATES.items()}}
            store.save(data)
        upgraded = False
        for k, v in data["templates"].items():
            # Starter roles saved before job-board fields existed get their sample values once.
            if v.get("updated_by") == "seed" and "key_skills" not in v and k in SEED_BOARD_FIELDS:
                v.update(SEED_BOARD_FIELDS[k]); upgraded = True
        self._t = {k: RoleTemplate.model_validate(v) for k, v in data["templates"].items()}
        if upgraded:
            self._save()

    def _save(self) -> None:
        self.store.save({"templates": {k: v.model_dump() for k, v in self._t.items()}})

    # ---- mapping used by tools ----
    def __getitem__(self, template_id: str) -> dict[str, Any]:
        return self._t[template_id].model_dump()

    def get(self, template_id: str, default: Any = None) -> dict[str, Any] | None:
        t = self._t.get(template_id)
        return t.model_dump() if t else default

    def __contains__(self, template_id: object) -> bool:
        return template_id in self._t

    def __iter__(self) -> Iterator[str]:
        return iter(self._t)

    def items(self):
        return ((k, v.model_dump()) for k, v in self._t.items())

    # ---- management ----
    def list(self, include_archived: bool = False) -> list[RoleTemplate]:
        return sorted((t for t in self._t.values() if include_archived or not t.archived), key=lambda t: (t.archived, t.role_family, t.title))

    def active(self, template_id: str) -> RoleTemplate | None:
        t = self._t.get(template_id)
        return t if t and not t.archived else None

    def _stamp(self, by: str) -> dict[str, str]:
        return {"updated_by": by, "updated_at": datetime.now(timezone.utc).isoformat()}

    def create(self, data: RoleTemplateIn, by: str) -> RoleTemplate:
        issues = fairness_issues(data)
        if issues:
            raise JDFairnessError(issues)
        base, n = slug(data.title), 2
        tid = base
        while tid in self._t:
            tid, n = f"{base}_{n}", n + 1
        t = RoleTemplate(**data.model_dump(), id=tid, **self._stamp(by))
        self._t[tid] = t
        self._save()
        return t

    def update(self, template_id: str, data: RoleTemplateIn, by: str) -> RoleTemplate:
        if template_id not in self._t:
            raise KeyError(template_id)
        issues = fairness_issues(data)
        if issues:
            raise JDFairnessError(issues)
        old = self._t[template_id]
        self._t[template_id] = RoleTemplate(**data.model_dump(), id=template_id, archived=old.archived, **self._stamp(by))
        self._save()
        return self._t[template_id]

    def set_archived(self, template_id: str, archived: bool, by: str) -> RoleTemplate:
        if template_id not in self._t:
            raise KeyError(template_id)
        t = self._t[template_id].model_copy(update={"archived": archived, **self._stamp(by)})
        self._t[template_id] = t
        self._save()
        return t
