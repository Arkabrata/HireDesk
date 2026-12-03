"""Naukri Resdex. Naukri has no public API; access comes through a partner integration on the Resdex contract.

ResdexConnector is the slot for that integration once Naukri shares endpoints and keys.
FakeResdex mimics it with sample profiles and a download quota.
"""

from __future__ import annotations

from typing import Any

from app.connectors.base import ConnectorNotConfigured


class ResdexConnector:
    def __init__(self, api_key: str | None, base_url: str | None) -> None:
        if not api_key or not base_url:
            raise ConnectorNotConfigured("Naukri Resdex API access has not been granted yet")
        self.api_key, self.base_url = api_key, base_url

    async def search(self, filters: dict[str, Any], keywords: list[str]) -> list[dict[str, Any]]:
        raise ConnectorNotConfigured("the Resdex connector is waiting on Naukri's partner API spec, so app/connectors/resdex.py has no endpoints yet")

    async def download_profile(self, profile_id: str) -> dict[str, Any]:
        raise ConnectorNotConfigured("the Resdex connector is waiting on Naukri's partner API spec, so app/connectors/resdex.py has no endpoints yet")

    def quota_left(self) -> int | None:
        return None


class FakeResdex:
    def __init__(self, daily_downloads: int = 50) -> None:
        self._quota = daily_downloads
        self._profiles = [
            {"id": "rdx_9001", "headline": "Retail sales associate, 3 yrs, apparel", "area": "Koramangala", "city": "Bengaluru", "languages": ["Kannada", "English"], "experience_years": 3, "last_active": "2026-11-26", "name": "S. Gowda", "phone": "+91 90000 09001", "email": "candidate.9001@example.com"},
            {"id": "rdx_9002", "headline": "Customer service executive, 1 yr", "area": "BTM Layout", "city": "Bengaluru", "languages": ["Hindi", "English"], "experience_years": 1, "last_active": "2026-11-18", "name": "P. Verma", "phone": "+91 90000 09002", "email": "candidate.9002@example.com"},
            {"id": "rdx_9003", "headline": "Store cashier, 2 yrs, footwear retail", "area": "Jayanagar", "city": "Bengaluru", "languages": ["Kannada", "Tamil", "English"], "experience_years": 2, "last_active": "2026-11-29", "name": "R. Iyer", "phone": "+91 90000 09003", "email": "candidate.9003@example.com"},
        ]

    async def search(self, filters: dict[str, Any], keywords: list[str]) -> list[dict[str, Any]]:
        langs = {l.lower() for l in filters.get("languages") or []}
        hits = [p for p in self._profiles if p["city"].lower() == filters["city"].lower()
                and (not langs or langs <= {l.lower() for l in p["languages"]})]
        # Search results are previews: no name or phone until a licensed download.
        return [{k: v for k, v in p.items() if k not in {"name", "phone", "email"}} for p in hits]

    async def download_profile(self, profile_id: str) -> dict[str, Any]:
        from app.tools.registry import ToolError

        if self._quota <= 0:
            raise ToolError("Resdex daily download quota used up")
        profile = next((p for p in self._profiles if p["id"] == profile_id), None)
        if not profile:
            raise ToolError(f"No Resdex profile {profile_id}")
        self._quota -= 1
        return dict(profile)

    def quota_left(self) -> int | None:
        return self._quota
