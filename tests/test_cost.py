import asyncio
from types import SimpleNamespace

import pytest

from app.agent.events import Run
from app.llm.pricing import usage_of


def resp(model, i, o, read=0, write=0):
    return SimpleNamespace(model=model, usage=SimpleNamespace(input_tokens=i, output_tokens=o,
                                                              cache_read_input_tokens=read, cache_creation_input_tokens=write))


def test_opus_cost_uses_all_four_token_kinds():
    call = usage_of(resp("claude-opus-5-5", 1_000_000, 100_000, read=2_000_000, write=400_000))
    # 1M x $4 + 0.1M x $20 + 2M x $0.20 + 0.4M x $5
    assert call.cost_usd == pytest.approx(4 + 2 + 0.4 + 2)


def test_unknown_model_counts_tokens_but_has_no_price():
    call = usage_of(resp("claude-some-fallback", 1000, 10))
    assert call.cost_usd is None and call.total_tokens == 1010


def test_providers_without_usage_are_skipped():
    assert usage_of(SimpleNamespace(content=[], stop_reason="end_turn")) is None


def test_run_totals_by_agent():
    async def go():
        run = Run(id="r", session_id="s", owner="u", request="x")
        await run.add_usage("coordinator", usage_of(resp("claude-opus-5-5", 2000, 500, read=6000)))
        await run.add_usage("sourcing", usage_of(resp("claude-opus-5-5", 1000, 300)))
        await run.add_usage("sourcing", usage_of(resp("claude-opus-5-5", 1000, 300)))
        return run
    run = asyncio.run(go())
    t = run.usage_totals()
    assert t["calls"] == 3 and run.usage["sourcing"]["calls"] == 2
    assert t["cost_usd"] == pytest.approx((4000 * 4 + 1100 * 20 + 6000 * 0.2) / 1e6)
    assert run.events[-1]["type"] == "usage" and run.events[-1]["run_usage"]["calls"] == 3
