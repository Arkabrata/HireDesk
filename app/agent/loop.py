"""The agent loop: call the model, run the tools it asks for, repeat until it answers.

Tools never reach the outside world directly: any tool marked `needs_approval`
only files a pending action (see app/approvals). So a whole run of this loop can
read and draft, but cannot post, spend, download or message without a recruiter.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.agent.summaries import call_line, result_line
from app.llm.gateway import LLMProvider
from app.llm.pricing import usage_of
from app.tools.registry import ToolContext, ToolRegistry

REFUSAL_REPLY = "I can't help with that request. If you think this is a mistake, rephrase it or ask an HR admin."


@dataclass
class AgentTurn:
    reply: str
    stop_reason: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def _text_of(content: list[Any]) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", None) == "text" and b.text).strip()


async def run_turn(
    provider: LLMProvider,
    registry: ToolRegistry,
    system: str,
    messages: list[dict],
    ctx: ToolContext,
    max_steps: int = 12,
) -> AgentTurn:
    """Advance one conversation by one user message. `messages` is mutated in place."""
    calls: list[dict[str, Any]] = []
    for _ in range(max_steps):
        await ctx.emit("agent", agent=ctx.agent, status="working", task="Thinking")
        response = await provider.complete(system=system, tools=registry.schemas(), messages=messages)
        call = usage_of(response)
        if call is not None and ctx.run is not None:
            await ctx.run.add_usage(ctx.agent, call)
        stop = response.stop_reason
        # Append the full content (thinking, fallback and tool_use blocks too), not just text.
        messages.append({"role": "assistant", "content": response.content})

        if stop == "refusal":
            await ctx.emit("agent", agent=ctx.agent, status="blocked", task="Declined the request")
            return AgentTurn(REFUSAL_REPLY, stop, calls)
        if stop == "pause_turn":
            continue

        tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if stop != "tool_use" or not tool_uses:
            if tool_uses:
                # Cut off mid tool call (e.g. max_tokens): drop the turn so history stays valid.
                messages.pop()
            reply = _text_of(response.content)
            if stop == "max_tokens":
                reply = (reply + "\n\n(My reply was cut short. Ask me to continue.)").strip()
            await ctx.emit("agent", agent=ctx.agent, status="done", task=reply.split("\n")[0][:140] or "Done")
            return AgentTurn(reply, stop, calls)

        thought = _text_of(response.content)
        if thought:
            await ctx.emit("note", agent=ctx.agent, text=thought[:300])
        outcomes = await asyncio.gather(*(_run_tool(registry, b, ctx) for b in tool_uses))
        results = []
        for block, outcome in zip(tool_uses, outcomes):
            result = {"type": "tool_result", "tool_use_id": block.id, "content": outcome.content}
            if outcome.is_error:
                result["is_error"] = True
            results.append(result)
            calls.append({"tool": block.name, "input": block.input, "is_error": outcome.is_error, "pending_approval_id": outcome.approval_id})
        # All results for one assistant turn go back in a single user message.
        messages.append({"role": "user", "content": results})

    await ctx.emit("agent", agent=ctx.agent, status="blocked", task="Stopped after too many steps")
    return AgentTurn("I stopped after too many steps. Try a narrower request.", "max_steps", calls)


async def _run_tool(registry: ToolRegistry, block: Any, ctx: ToolContext):
    await ctx.emit("agent", agent=ctx.agent, status="working", task=f"Using {block.name}")
    await ctx.emit("tool_call", agent=ctx.agent, call_id=block.id, tool=block.name, line=call_line(block.name, block.input))
    outcome = await registry.execute(block.name, block.input, ctx)
    await ctx.emit("tool_result", agent=ctx.agent, call_id=block.id, tool=block.name, is_error=outcome.is_error,
                   line=result_line(outcome.content, outcome.is_error))
    return outcome
