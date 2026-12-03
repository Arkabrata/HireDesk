"""Typed tools. Inputs are Pydantic models; the model's arguments are validated before anything runs.

A tool with `needs_approval=True` never runs from the agent loop. Instead it files a
PendingAction and tells the model the approval id; the handler runs only when a
person approves it through the API.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from pydantic import BaseModel, ValidationError

from app.tools.roles import Actor, Role

if TYPE_CHECKING:
    from app.agent.events import Run
    from app.approvals.queue import ApprovalQueue
    from app.hr_agent.services import Services
    from app.llm.gateway import LLMProvider


class ToolError(Exception):
    """A problem the model should see and can recover from (bad id, blocked filter, vendor not set up)."""


@dataclass
class ToolContext:
    actor: Actor
    services: "Services"
    approvals: "ApprovalQueue"
    agent: str = "hr_agent"           # which agent is calling, for events and audit
    run: "Run | None" = None          # live event stream, when the console is watching
    approval_wait: float = 0          # >0: pause the agent until a person decides (seconds)
    llm: "LLMProvider | None" = None  # used by the coordinator to run specialist agents
    max_steps: int = 12

    async def emit(self, type: str, **data: Any) -> None:
        if self.run is not None:
            await self.run.emit(type, **data)


Handler = Callable[[Any, ToolContext], Awaitable[Any]]


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Handler
    needs_approval: bool = False
    approver_role: Role = Role.recruiter
    summarize: Callable[[Any], str] | None = None
    min_role: Role = Role.store_manager
    preview: Callable[[Any, "ToolContext"], str] | None = None  # detail shown on the approval card

    def schema(self) -> dict[str, Any]:
        schema = _inline_refs(self.input_model.model_json_schema())
        return {"name": self.name, "description": self.description, "input_schema": schema}


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Replace Pydantic's $defs/$ref with the nested schemas so each tool schema is self-contained."""
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    approval_id: str | None = None


def _dump(value: Any) -> str:
    if isinstance(value, str):
        return value  # plain text (e.g. a specialist's report) goes to the model as written
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, default=str, ensure_ascii=False)


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {t.name: t for t in tools}
        # Sorted, fixed list so the cached prompt prefix stays byte-identical between turns.
        self._schemas = [self._tools[name].schema() for name in sorted(self._tools)]

    def schemas(self) -> list[dict[str, Any]]:
        return self._schemas

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(f"Unknown tool {name}") from None

    async def execute(self, name: str, raw_input: Any, ctx: ToolContext) -> ToolOutcome:
        try:
            tool = self.get(name)
            if not ctx.actor.role.at_least(tool.min_role):
                raise ToolError(f"{tool.name} needs role {tool.min_role.value} or above")
            args = tool.input_model.model_validate(raw_input)
        except ToolError as e:
            return ToolOutcome(f"Error: {e}", is_error=True)
        except ValidationError as e:
            return ToolOutcome(f"Error: invalid arguments for {name}: {e.errors(include_url=False)}", is_error=True)

        if tool.needs_approval:
            summary = tool.summarize(args) if tool.summarize else f"{tool.name} {args.model_dump(mode='json')}"
            detail = tool.preview(args, ctx) if tool.preview else None
            action = ctx.approvals.submit(tool.name, args.model_dump(mode="json"), summary, tool.approver_role, ctx.actor,
                                          run=ctx.run, agent=ctx.agent, detail=detail)
            if ctx.approval_wait > 0:
                return await self._wait_for_decision(action, ctx)
            return ToolOutcome(
                _dump({"status": "pending_approval", "approval_id": action.id, "summary": summary,
                       "approver_role": tool.approver_role.value,
                       "note": "Nothing has happened yet. Tell the user it is waiting for their approval."}),
                approval_id=action.id,
            )

        try:
            return ToolOutcome(_dump(await tool.handler(args, ctx)))
        except ToolError as e:
            return ToolOutcome(f"Error: {e}", is_error=True)
        finally:
            _persist(ctx)

    async def _wait_for_decision(self, action: Any, ctx: ToolContext) -> ToolOutcome:
        await ctx.emit("agent", agent=ctx.agent, status="waiting", task=f"Waiting for approval: {action.summary}")
        await ctx.emit("approval", agent=ctx.agent, approval={
            "id": action.id, "tool": action.tool_name, "summary": action.summary,
            "approver_role": action.approver_role.value, "detail": action.detail, "args": action.args})
        decided = await ctx.approvals.wait(action.id, ctx.approval_wait)
        status = decided.status.value
        await ctx.emit("approval_decided", agent=ctx.agent, approval_id=action.id, status=status, by=decided.decided_by)
        await ctx.emit("agent", agent=ctx.agent, status="working", task="Continuing")
        if status == "approved":
            return ToolOutcome(_dump({"status": "approved", "approved_by": decided.decided_by, "result": decided.result}), approval_id=action.id)
        if status == "rejected":
            return ToolOutcome(_dump({"status": "rejected", "rejected_by": decided.decided_by, "reason": decided.note,
                                      "note": "Nothing happened. Do not retry; tell the user."}), approval_id=action.id)
        if status == "failed":
            return ToolOutcome(f"Error: approved, but it failed: {decided.error}", is_error=True, approval_id=action.id)
        return ToolOutcome(_dump({"status": "pending_approval", "approval_id": action.id, "summary": action.summary,
                                  "note": "Still waiting. Tell the user it is in their approvals inbox."}), approval_id=action.id)

    async def run_approved(self, tool_name: str, args: dict[str, Any], ctx: ToolContext) -> Any:
        """Run a tool's handler after a person approved it. Raises ToolError on failure."""
        tool = self.get(tool_name)
        try:
            return await tool.handler(tool.input_model.model_validate(args), ctx)
        finally:
            _persist(ctx)


def _persist(ctx: ToolContext) -> None:
    """Tools change shared state in place; save it after every call so a restart loses nothing."""
    persist = getattr(ctx.services, "persist", None)
    if callable(persist):
        persist()
