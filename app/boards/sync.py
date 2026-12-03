"""Pull new applications from every connected job board into the matching job in the hiring system.

Runs from Settings ("Sync applications"); in production Cloud Scheduler calls POST /hr/boards/sync every 15 minutes.
Applicants go to that job only; they aren't added to the talent pool for other roles.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.integrations.common import safe_error


async def sync_applications(services: Any) -> dict[str, Any]:
    checked, added, errors = 0, Counter(), []
    for draft in services.job_drafts.values():
        job_id = draft.get("hr_job_id")
        for board, p in (draft.get("postings") or {}).items():
            if p["status"] != "live" or not p.get("board_job_id") or not job_id:
                continue
            plugin = services.boards.plugin(board)
            if plugin is None:
                continue
            checked += 1
            seen = set(p.setdefault("synced", []))
            try:
                for app in await plugin.applications(p["board_job_id"]):
                    if app["id"] in seen:
                        continue
                    await services.hiring.add_candidate(job_id, {"id": f"{board}_{app['id']}", "name": app["name"], "phone": app.get("phone")}, board)
                    p["synced"].append(app["id"])
                    seen.add(app["id"])
                    added[board] += 1
            except Exception as e:  # keep going with the other boards
                errors.append(f"{draft['title']} on {board}: {safe_error(e, board)}")
    return {"at": datetime.now(timezone.utc).isoformat(), "postings_checked": checked,
            "new_applications": sum(added.values()), "by_board": dict(added), "errors": errors}
