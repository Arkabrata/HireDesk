"""Blocks searches and job-ad text that filter on protected traits or obvious proxies for them.

This is a backstop. The system prompt also tells the agent never to do this, and
the structured search filters have no fields for these traits at all.
"""

from __future__ import annotations

import re

_PATTERNS: dict[str, str] = {
    "gender": r"\b(male|female|men|women|man|woman|boys?|girls?|gender|ladies|lady|gents|gentlemen|"
              r"sales(?:man|men|woman|women|girls?|boys?|lady|ladies)|(?:fore|chair|delivery|watch|store|handy|work|camera)(?:man|men)|"
              r"office\s*boys?|he/she|she/he)\b",
    "age": r"\b(age[ds]?|aged|young(er)?|old(er)?)\b|\b(under|below|above|over|less than|more than|between)\s+\d{2}(?!\s*(?:km|kms|kilomet|min|minutes|%|\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|exp)))\b",
    "religion": r"\b(religion|religious|hindu|muslim|christian|sikh|jain|buddhist|parsi)\b",
    "caste": r"\b(caste|brahmin|dalit|sc/st|obc)\b",
    "marital status": r"\b(married|unmarried|marital|spouse|husband|wife)\b",
    "health or pregnancy": r"\b(pregnan\w*|disab\w*|health condition|medical history)\b",
    "appearance": r"\b(fair[- ]skinned|fair complexion|good[- ]looking|attractive|photo)\b",
}
_COMPILED = {trait: re.compile(p, re.IGNORECASE) for trait, p in _PATTERNS.items()}


def protected_traits_in(text: str | None) -> list[str]:
    if not text:
        return []
    return [trait for trait, rx in _COMPILED.items() if rx.search(text)]


def check_text(text: str | None, where: str) -> None:
    from app.tools.registry import ToolError

    traits = protected_traits_in(text)
    if traits:
        raise ToolError(
            f"Blocked: the {where} refers to {', '.join(traits)}. HireDesk does not filter or "
            "advertise on protected traits. Remove that part and try again."
        )
