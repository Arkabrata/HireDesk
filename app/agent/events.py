"""Live run events. Every agent step is published here; the console streams them over SSE."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator


@dataclass
class Run:
    id: str
    session_id: str
    owner: str
    request: str
    status: str = "running"  # running | done | failed
    reply: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, dict[str, Any]] = field(default_factory=dict)  # per agent: calls, tokens, cost
    _changed: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def emit(self, type: str, **data: Any) -> None:
        event = {"seq": len(self.events), "type": type, "at": datetime.now(timezone.utc).isoformat(), **data}
        async with self._changed:
            self.events.append(event)
            self._changed.notify_all()

    def usage_totals(self) -> dict[str, Any]:
        keys = ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
        total = {k: sum(a[k] for a in self.usage.values()) for k in keys}
        costs = [a["cost_usd"] for a in self.usage.values()]
        total["cost_usd"] = None if any(c is None for c in costs) else round(sum(costs), 6)
        total["unpriced_models"] = sorted({m for a in self.usage.values() for m in a["unpriced_models"]})
        return total

    async def add_usage(self, agent: str, call: Any) -> None:
        a = self.usage.setdefault(agent, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                                          "cache_write_tokens": 0, "cost_usd": 0.0, "unpriced_models": []})
        a["calls"] += 1
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            a[k] += getattr(call, k)
        if call.cost_usd is None:
            a["unpriced_models"] = sorted(set(a["unpriced_models"]) | {call.model})
            a["cost_usd"] = None
        elif a["cost_usd"] is not None:
            a["cost_usd"] = round(a["cost_usd"] + call.cost_usd, 6)
        await self.emit("usage", agent=agent, model=call.model, call_cost_usd=call.cost_usd,
                        agent_usage=dict(a), run_usage=self.usage_totals())

    async def finish(self, status: str, reply: str | None = None) -> None:
        self.status, self.reply = status, reply
        await self.emit("run_done", status=status, reply=reply, usage=self.usage_totals())

    async def stream(self, after: int = -1) -> AsyncIterator[dict[str, Any]]:
        """Yield past events, then new ones as they arrive, until the run ends."""
        i = after + 1
        while True:
            async with self._changed:
                while i >= len(self.events) and self.status == "running":
                    await self._changed.wait()
                batch = self.events[i:]
            for e in batch:
                yield e
            i += len(batch)
            if self.status != "running" and i >= len(self.events):
                return


class RunStore:
    """In memory for the scaffold. Production keeps runs and events in Postgres so a page reload or a
    second Cloud Run instance can pick them up."""

    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}

    def create(self, session_id: str, owner: str, request: str) -> Run:
        run = Run(id=f"run_{uuid.uuid4().hex[:10]}", session_id=session_id, owner=owner, request=request)
        self._runs[run.id] = run
        return run

    def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)
