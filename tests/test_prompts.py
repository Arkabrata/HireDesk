from app.hr_agent.agents import SPECIALISTS
from app.hr_agent.prompt import COORDINATOR_PROMPT, SYSTEM_PROMPT


def all_prompts():
    return {"single": SYSTEM_PROMPT, "coordinator": COORDINATOR_PROMPT, **{k: v.prompt for k, v in SPECIALISTS.items()}}


def test_every_agent_refers_to_candidates_by_name_or_id_without_guessing_gender():
    for name, prompt in all_prompts().items():
        assert "by name or candidate id" in prompt, name
        assert "they/them" in prompt, name


def test_every_agent_gets_the_no_ranking_rule():
    for name, prompt in all_prompts().items():
        assert "rank" in prompt and "shortlist" in prompt, name
