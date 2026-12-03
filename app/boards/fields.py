"""HireDesk's job fields, the vocabulary every job-board plugin maps its own API fields from."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

WORK_MODE = {"in_office": "On-site", "hybrid": "Hybrid", "remote": "Remote"}
EMPLOYMENT = {"full_time": "Full time", "part_time": "Part time", "contract": "Contract", "internship": "Internship"}

# source name -> what it means (shown in Settings next to each portal's field)
SOURCES: dict[str, str] = {
    "title": "Job title", "description_html": "Full description (HTML)", "description_text": "Full description (plain text)",
    "city": "City", "cities": "City (as a list)", "location": "Store area and city", "country": "Country (India)", "key_skills": "Key skills (list)",
    "key_skills_csv": "Key skills (comma-separated)", "experience_min": "Minimum experience (years)",
    "experience_max": "Maximum experience (years)", "salary_min_annual": "Minimum salary (₹ a year)",
    "salary_max_annual": "Maximum salary (₹ a year)", "salary_min_monthly": "Minimum salary (₹ a month)",
    "salary_max_monthly": "Maximum salary (₹ a month)", "show_salary": "Show salary (yes/no)", "currency": "Currency (INR)",
    "industry": "Industry", "functional_area": "Functional area", "naukri_role": "Role (Naukri list)", "work_mode": "Work mode",
    "employment_type": "Employment type", "education": "Education", "vacancies": "Number of openings",
    "screener_questions": "Screening questions", "apply_url": "Apply link (careers page)", "company_name": "Company name",
    "company_website": "Company website", "reference_id": "HireDesk job reference", "posted_at": "Posting date",
}


def description_html(draft: dict[str, Any]) -> str:
    def ul(items: list[str]) -> str:
        return "<ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in items) + "</ul>" if items else ""

    return (f"<p>{html.escape(draft['summary'])}</p>"
            + (f"<h3>What you'll do</h3>{ul(draft.get('responsibilities', []))}" if draft.get("responsibilities") else "")
            + (f"<h3>What you need</h3>{ul(draft.get('requirements', []))}" if draft.get("requirements") else "")
            + f"<p>Location: {html.escape(draft['location'])}</p>")


def description_text(draft: dict[str, Any]) -> str:
    out = [draft["summary"]]
    if draft.get("responsibilities"):
        out += ["", "What you'll do:"] + [f"- {x}" for x in draft["responsibilities"]]
    if draft.get("requirements"):
        out += ["", "What you need:"] + [f"- {x}" for x in draft["requirements"]]
    return "\n".join(out + ["", f"Location: {draft['location']}"])


def job_fields(draft: dict[str, Any], company: dict[str, str]) -> dict[str, Any]:
    """Every source value for one draft. Plugins pick from this by name."""
    lo, hi = draft.get("salary_min_annual"), draft.get("salary_max_annual")
    careers = (company.get("careers_url") or "").rstrip("/")
    return {
        "title": draft["title"], "description_html": description_html(draft), "description_text": description_text(draft),
        "city": draft["location"].split(",")[-1].strip(), "cities": [draft["location"].split(",")[-1].strip()], "location": draft["location"], "country": "India",
        "key_skills": list(draft.get("key_skills") or []), "key_skills_csv": ", ".join(draft.get("key_skills") or []),
        "experience_min": draft.get("experience_min"), "experience_max": draft.get("experience_max"),
        "salary_min_annual": lo, "salary_max_annual": hi,
        "salary_min_monthly": round(lo / 12) if lo else None, "salary_max_monthly": round(hi / 12) if hi else None,
        "show_salary": bool(draft.get("show_salary", True)), "currency": "INR",
        "industry": draft.get("industry") or None, "functional_area": draft.get("functional_area") or None,
        "naukri_role": draft.get("naukri_role") or None, "work_mode": WORK_MODE.get(draft.get("work_mode", "in_office")),
        "employment_type": EMPLOYMENT.get(draft.get("employment_type", "full_time")), "education": draft.get("education") or None,
        "vacancies": int(draft.get("vacancies") or 1), "screener_questions": list(draft.get("screener_questions") or [])[:10],
        "apply_url": f"{careers}?job={draft['draft_id']}" if careers else None,
        "company_name": company.get("name") or None, "company_website": company.get("website") or None,
        "reference_id": draft["draft_id"], "posted_at": datetime.now(timezone.utc).isoformat(),
    }
