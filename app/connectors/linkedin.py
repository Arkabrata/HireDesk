"""LinkedIn. There is no customer-facing candidate search API, so the agent prepares the search and
the message, a recruiter runs them in LinkedIn Recruiter, and saved profiles reach the hiring system
through Recruiter System Connect (if it supports it)."""

from __future__ import annotations

ROLE_TITLES = {
    "fashion_consultant": ["fashion consultant", "retail sales associate", "fashion advisor", "sales executive"],
    "cashier": ["cashier", "billing executive", "retail cashier"],
    "visual_merchandiser": ["visual merchandiser", "VM executive", "display designer"],
    "picker_packer": ["picker", "packer", "warehouse associate", "fulfilment associate"],
}


def _or(terms: list[str]) -> str:
    quoted = [f'"{t}"' if " " in t else t for t in terms]
    return "(" + " OR ".join(quoted) + ")" if len(quoted) > 1 else quoted[0]


def build_boolean_search(role_template: str, skills: list[str], location: str, titles: list[str] | None = None) -> dict[str, str]:
    titles = titles or ROLE_TITLES.get(role_template, [role_template.replace("_", " ")])
    parts = [_or(titles)]
    if skills:
        parts.append(_or(skills))
    return {
        "title_search": _or(titles),
        "keywords": " AND ".join(parts),
        "location": location,
        "how_to_use": "Paste into LinkedIn Recruiter: titles into Job title, the keywords string into Keywords, and set Location. Save good profiles to the project so they sync into the hiring system.",
    }
