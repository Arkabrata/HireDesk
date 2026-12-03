"""Short, human-readable lines for the console: what a tool was asked, and what came back."""

from __future__ import annotations

import json
from typing import Any


def _short(text: str, n: int = 140) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def call_line(tool: str, args: Any) -> str:
    if not isinstance(args, dict):
        return f"{tool}()"
    parts = []
    for k, v in args.items():
        if isinstance(v, dict):
            v = ", ".join(f"{kk}={vv}" for kk, vv in v.items() if vv not in (None, [], ""))
            parts.append(f"{k}({v})")
        elif v not in (None, [], ""):
            parts.append(f"{k}={json.dumps(v, ensure_ascii=False)}")
    return _short(f"{tool}({', '.join(parts)})", 160)


def result_line(content: str, is_error: bool) -> str:
    """One display line for the console. Never lets a display problem stop a run."""
    try:
        return _result_line(content, is_error)
    except Exception:  # noqa: BLE001 - display only
        return _short(str(content))


def _result_line(content: str, is_error: bool) -> str:
    if is_error:
        return _short(content)
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return _short(content)
    if isinstance(data, list):
        return f"{len(data)} items"
    if not isinstance(data, dict):
        return _short(str(data))
    if data.get("status") in {"approved", "rejected", "pending_approval"}:
        inner = data.get("result")
        head = {"approved": "approved", "rejected": "rejected by " + str(data.get("rejected_by")), "pending_approval": "waiting for approval"}[data["status"]]
        return head + (f" · {result_line(json.dumps(inner), False)}" if inner else "")
    if "results" in data:
        names = ", ".join(r.get("name", r.get("candidate_id", "?")) for r in data["results"][:5])
        return f"{data.get('count', len(data['results']))} candidates" + (f": {names}" if names else "")
    if "previews" in data:
        return f"{data['count']} previews, contact hidden · {data.get('downloads_left_today')} downloads left"
    if "drafts" in data:
        return f"{len(data['drafts'])} drafts: " + ", ".join(d["draft_id"] for d in data["drafts"])
    if "jobs" in data:
        return f"{len(data['jobs'])} jobs: " + ", ".join(str(j.get("job_id") or j.get("title") or j.get("draft_id")) if isinstance(j, dict) else str(j) for j in data["jobs"])
    if "keywords" in data:
        return _short("search: " + data["keywords"])
    if "queued" in data:
        return f"{data['queued']} messages queued for WhatsApp"
    if "draft_id" in data:
        return f"draft {data['draft_id']} for {data.get('recipients')} people"
    return _short(", ".join(f"{k}: {v}" for k, v in data.items() if k not in {"note", "next_step"}))
