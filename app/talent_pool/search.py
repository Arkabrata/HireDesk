"""Search over the company's own candidates: past applicants and HireDesk chat leads.

Only people who agreed to be contacted about future roles are searchable. Results are
filtered, then sorted by distance and recent activity. There is no relevance score to
rank people by; each result says which of the recruiter's criteria it meets.

Production swaps the in-memory list for Postgres + pgvector, keeping this interface.
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

Shift = Literal["morning", "evening", "night", "weekend"]
RoleFamily = Literal["store", "warehouse", "corporate"]


class TalentFilters(BaseModel):
    city: str = Field(description="City, e.g. Bengaluru")
    near_area: str | None = Field(None, description="Neighbourhood to measure distance from, e.g. Koramangala")
    radius_km: float = Field(8, ge=1, le=50)
    role_family: RoleFamily | None = None
    languages: list[str] = Field(default_factory=list, description="Candidate must speak all of these")
    shifts: list[Shift] = Field(default_factory=list, description="Candidate must be available for all of these")
    min_experience_years: float | None = Field(None, ge=0)


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


class TalentPool:
    def __init__(self, candidates: list[dict[str, Any]], areas: dict[str, tuple[float, float]], city: str = "Bengaluru") -> None:
        self._candidates = candidates
        self._areas = areas
        self._city = city  # sample data is single-city

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        return next((c for c in self._candidates if c["id"] == candidate_id), None)

    def search(self, f: TalentFilters, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        if f.city.lower() != self._city.lower():
            return []
        origin = self._areas.get((f.near_area or "").lower())
        words = {w for w in re.findall(r"[a-z]+", query.lower()) if len(w) > 3}
        out = []
        for c in self._candidates:
            if not c["contact_consent"]:
                continue
            reasons = []
            if f.role_family:
                if f.role_family not in c["role_families"]:
                    continue
                reasons.append(f"interested in {f.role_family} roles")
            spoken = {l.lower() for l in c["languages"]}
            if f.languages:
                if not {l.lower() for l in f.languages} <= spoken:
                    continue
                reasons.append("speaks " + ", ".join(f.languages))
            if f.shifts:
                if not set(f.shifts) <= set(c["shifts"]):
                    continue
                reasons.append("available " + ", ".join(f.shifts))
            if f.min_experience_years is not None:
                if c["experience_years"] < f.min_experience_years:
                    continue
                reasons.append(f"{c['experience_years']:g} years' experience")
            distance = None
            if origin:
                home = self._areas.get(c["area"].lower())
                if home is None:
                    continue
                distance = round(_km(origin, home), 1)
                if distance > f.radius_km:
                    continue
                reasons.append(f"{distance} km from {f.near_area}")
            matched = sorted(w for w in words if w in c["experience"].lower())
            if matched:
                reasons.append("experience mentions " + ", ".join(matched))
            out.append({
                "candidate_id": c["id"], "name": c["name"], "area": c["area"], "languages": c["languages"],
                "experience": c["experience"], "experience_years": c["experience_years"], "shifts": c["shifts"],
                "last_active": c["last_active"].isoformat(), "source": c["source"],
                "distance_km": distance, "match_reasons": reasons,
            })
        # Nearest first; at equal distance, most recently active first (sorts are stable).
        out.sort(key=lambda r: r["last_active"], reverse=True)
        out.sort(key=lambda r: r["distance_km"] if r["distance_km"] is not None else 1e9)
        return out[:limit]
