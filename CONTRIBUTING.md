# Contributing to HireDesk

Thanks for helping. HireDesk is a hiring tool, so two things matter as much as working code: candidates are treated fairly, and nothing reaches the outside world without a person's approval.

## Set up

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
LLM_PROVIDER=demo .venv/bin/uvicorn app.main:app --reload
```

Tests never call a real model or vendor. Keep it that way: use the fakes in `tests/` and `httpx.MockTransport` for HTTP.

## Good first contributions

- **A job-board plugin:** add a `BoardPluginSpec` to [app/boards/catalog.py](app/boards/catalog.py) with its connection fields, posting fields and endpoints. Most portals need no other code.
- **An HRMS, email or calendar connector:** follow an existing one in `app/hiring/` or `app/messaging/`, with a practice-friendly test.
- **A model provider check:** run the demo hire on another provider and report where it struggles.

## Rules for every change

- **Approvals stay in place.** Any tool that posts, spends credits, downloads a profile or messages a candidate must be `needs_approval`.
- **No scoring or ranking of people.** Reviews show evidence against requirements; only a person shortlists or rejects.
- **No protected traits** (gender, age, religion, caste, marital status, health, appearance) in searches, ads or filters.
- **No keys in the code.** Secrets go through Settings and the secret store; `tests/test_llm_key.py` fails if a key is committed.
- **Official APIs only.** Never log in to a job site with someone's password or scrape it.

## Pull requests

Keep each PR to one change, add or update tests, and describe what a recruiter would see differently. Run `pytest` before you open it.
