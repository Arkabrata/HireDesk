"""Read a pay band as people write it and turn it into the annual rupee range Naukri asks for."""

from __future__ import annotations

import re


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def annual_range(pay_band: str | None) -> tuple[int, int] | None:
    """'₹18,000-22,000 per month' -> (216000, 264000); '3-4 LPA' -> (300000, 400000). None if unreadable."""
    if not pay_band:
        return None
    t = pay_band.lower().replace("–", "-").replace(" to ", "-")
    if t.strip().startswith("sample"):
        return None
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*(lakh|lac|l|k)?\s*-\s*₹?\s*([\d,]+(?:\.\d+)?)\s*(lakh|lac|l|k)?", t)
    single = None if m else re.search(r"([\d,]+(?:\.\d+)?)\s*(lakh|lac|l|k)?", t)
    if not m and not single:
        return None
    if m:
        lo, lo_u, hi, hi_u = m.group(1), m.group(2), m.group(3), m.group(4)
    else:
        lo, lo_u, hi, hi_u = single.group(1), single.group(2), single.group(1), single.group(2)
    unit = hi_u or lo_u
    scale = {"lakh": 100_000, "lac": 100_000, "l": 100_000, "k": 1_000}.get(unit or "", 1)
    lo_v, hi_v = _num(lo) * ({"lakh": 100_000, "lac": 100_000, "l": 100_000, "k": 1_000}.get(lo_u or "", scale)), _num(hi) * scale
    yearly = bool(re.search(r"lpa|per annum|p\.a\.|/year|per year|annual|ctc", t)) or unit in {"lakh", "lac", "l"}
    if not yearly:
        lo_v, hi_v = lo_v * 12, hi_v * 12
    if lo_v <= 0 or hi_v < lo_v:
        return None
    return int(round(lo_v)), int(round(hi_v))
