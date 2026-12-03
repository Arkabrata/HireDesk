"""The agent team. A coordinator plans and hands tasks to specialists; each specialist has its own
instructions and only the tools for its job. They share one backend, one LLM gateway and one
approval queue."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, Field

from app.agent.loop import run_turn
from app.hr_agent.prompt import COORDINATOR_PROMPT, FAIRNESS_RULES
from app.tools.registry import Tool, ToolContext, ToolError, ToolRegistry

SpecialistName = Literal["job_writer", "posting", "sourcing", "reviewer", "outreach", "inbox", "scheduler"]


@dataclass(frozen=True)
class AgentSpec:
    name: str
    title: str
    tools: tuple[str, ...]
    instructions: str

    @property
    def prompt(self) -> str:
        return (f"You are the {self.title} agent on the HireDesk hiring team. "
                f"The Coordinator gives you one task; do it with your tools, then reply with a short report "
                f"for the Coordinator.\n\n{self.instructions}\n\n{FAIRNESS_RULES}\n\n"
                "Report format: 2-5 plain lines. Always include every id you created or found "
                "(draft ids jd_…, job ids job_…, candidate ids cand_…, approval ids apr_…), and say clearly "
                "if a person rejected something or it is still waiting for approval.")


SPECIALISTS: dict[str, AgentSpec] = {s.name: s for s in [
    AgentSpec("job_writer", "Job Writer", ("list_role_templates", "list_stores", "list_job_boards", "draft_job_ad", "update_job_draft"),
              "Draft job ads, one per store, and change drafts when asked. Use list_role_templates to pick the role "
              "template and list_stores to get store ids. If no template fits the role, say so; HR adds roles in the JD library. "
              "Never invent pay: use the pay band you were given. A role default starting with 'Sample' is a "
              "placeholder; report that the real pay is needed. Put asked-for requirements (languages, shifts) "
              "in extra_requirements. Report any missing board fields or warnings."),
    AgentSpec("posting", "Posting", ("list_job_boards", "create_jobs", "publish_jobs", "close_job", "posting_report"),
              "Create jobs in the hiring system from draft ids, post them to the connected job boards you were asked for, "
              "close jobs, and report on applies. Create first, then publish the job ids you got back. If a person "
              "rejects a step, stop and report it. Report any board that was skipped and why."),
    AgentSpec("sourcing", "Sourcing", ("list_role_templates", "search_talent_pool", "search_resdex", "build_linkedin_search",
                                        "add_to_pipeline", "list_pipeline"),
              "Find candidates. Search the own talent pool first, then Resdex previews if asked for more, and "
              "write a LinkedIn Recruiter search when LinkedIn is mentioned. You cannot search LinkedIn yourself. "
              "When you're given a job ad id (jd_…), add the candidates who match to its pipeline with add_to_pipeline. "
              "Never rank or shortlist; list who matched and why."),
    AgentSpec("reviewer", "Reviewer", ("list_pipeline", "get_review_material", "save_review"),
              "Review candidates in a job's pipeline. For each one, get_review_material, then save_review with one entry per "
              "job requirement and key skill: shown, partly or not_shown, quoting the evidence from the profile. Add questions "
              "to check things the profile doesn't show. Never score, rank, recommend or reject; a recruiter shortlists in the "
              "Pipeline tab."),
    AgentSpec("outreach", "Outreach", ("list_pipeline", "draft_email", "send_emails", "draft_outreach", "send_outreach"),
              "Invite candidates. By email: only shortlisted candidates; draft one email with {first_name}, the role, store and "
              "pay (from list_pipeline's job), how their details were found, and how to opt out (reply STOP), then send_emails (it waits for approval). "
              "By WhatsApp: draft_outreach then send_outreach. Write in the language asked for (English if none)."),
    AgentSpec("inbox", "Inbox", ("check_inbox", "list_pipeline", "record_reply", "draft_reply", "send_reply"),
              "Handle candidates' email replies. check_inbox, then record_reply for each reply: interested, declined, question, "
              "chose_slot (with the slot they picked from offered_slots) or other, with a one-line summary. For questions, "
              "draft_reply with a short, factual answer using only facts from the job ad; if you don't know, say the hiring "
              "team will confirm. send_reply waits for approval. Don't answer questions about pay you weren't given. "
              "A candidate's last_reply in list_pipeline is their latest email. Never send the same answer twice: if their latest "
              "email was already answered, only send a follow_up when the task gives new facts (for example shift timings)."),
    AgentSpec("scheduler", "Scheduler", ("list_pipeline", "find_slots", "offer_slots", "book_interview", "change_interview"),
              "Arrange interviews. For interested candidates: find_slots for their job (3 per candidate), then offer_slots with "
              "different times for each person, up to three each. "
              "When a candidate has a chosen_slot in list_pipeline, call book_interview with it straight away; it is held "
              "for them, so it won't appear in find_slots. book_interview re-checks the calendar. Move or cancel with change_interview. "
              "Every email and calendar change waits for approval."),
]}


class Delegate(BaseModel):
    agent: SpecialistName
    task: str = Field(description="Everything the specialist needs: stores, role, boards, ids, languages. It sees nothing else.")


def build_team(all_tools: ToolRegistry) -> tuple[ToolRegistry, dict[str, ToolRegistry]]:
    """Returns the coordinator's registry (just `delegate`) and one registry per specialist."""
    registries = {name: ToolRegistry([all_tools.get(t) for t in spec.tools]) for name, spec in SPECIALISTS.items()}

    async def delegate(a: Delegate, ctx: ToolContext) -> str:
        spec = SPECIALISTS[a.agent]
        if ctx.llm is None:
            raise ToolError("No model configured for specialist agents")
        await ctx.emit("handoff", **{"from": ctx.agent, "to": spec.name, "label": a.task[:80], "task": a.task})
        await ctx.emit("agent", agent=spec.name, status="working", task=a.task[:160])
        turn = await run_turn(ctx.llm, registries[spec.name], spec.prompt, [{"role": "user", "content": a.task}],
                              replace(ctx, agent=spec.name), ctx.max_steps)
        await ctx.emit("handoff", **{"from": spec.name, "to": ctx.agent, "label": "report"})
        return f"{spec.title} report:\n{turn.reply}"

    coordinator = ToolRegistry([all_tools.get("pipeline_overview"), Tool(
        "delegate",
        "Hand one task to a specialist agent and get its report back. Call it several times in one turn to run "
        "independent tasks in parallel (for example job_writer and sourcing together).",
        Delegate, delegate)])
    return coordinator, registries


__all__ = ["COORDINATOR_PROMPT", "SPECIALISTS", "build_team"]
