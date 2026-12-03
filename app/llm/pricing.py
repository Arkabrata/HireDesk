"""Cost of a model call from its token usage.

List prices in USD per million tokens. Cache writes assume the 5-minute cache (1.25x input).
Check https://claude.com/pricing before relying on these for budgets; update the table when prices change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# model: (input, output, cache read, cache write)
PRICES_PER_MTOK: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}


@dataclass
class CallUsage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None = None  # None when the model isn't in the price table

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens


def usage_of(response: Any, fallback_model: str = "unknown") -> CallUsage | None:
    """Read token usage from an SDK response. Returns None for providers that report none (demo, tests)."""
    u = getattr(response, "usage", None)
    if u is None:
        return None
    call = CallUsage(
        model=getattr(response, "model", None) or fallback_model,
        input_tokens=getattr(u, "input_tokens", 0) or 0,
        output_tokens=getattr(u, "output_tokens", 0) or 0,  # includes thinking tokens
        cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
    )
    price = PRICES_PER_MTOK.get(call.model)
    custom = getattr(response, "price_per_mtok", None)  # (input, output) an HR admin entered for a non-Claude model
    if not price and custom:
        price = (custom[0], custom[1], custom[0], custom[0])
    if price:
        p_in, p_out, p_read, p_write = price
        call.cost_usd = (call.input_tokens * p_in + call.output_tokens * p_out
                         + call.cache_read_tokens * p_read + call.cache_write_tokens * p_write) / 1_000_000
    return call
