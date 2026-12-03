<a href="https://hiredesk-phi.vercel.app"><img src="docs/banner.jpg" alt="HireDesk: the open-source AI hiring team for HR, from job post to booked interview" width="100%"></a>

<p align="center">
  <a href="https://github.com/Arkabrata/HireDesk/actions/workflows/ci.yml"><img src="https://github.com/Arkabrata/HireDesk/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0a84ff" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/AI-Claude_·_OpenAI_·_Gemini-6366f1" alt="Claude, OpenAI or Gemini">
  <img src="https://img.shields.io/badge/job_boards-13_plugins-ff9f0a" alt="13 job-board plugins">
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-30d158" alt="PRs welcome"></a>
</p>

<h3 align="center">
  <a href="https://hiredesk-phi.vercel.app">▶ Try the live demo</a>
  &nbsp;·&nbsp; <a href="#-quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="#-features">Features</a>
  &nbsp;·&nbsp; <a href="#-the-agent-team">Agent team</a>
  &nbsp;·&nbsp; <a href="#-ai-models">AI models</a>
  &nbsp;·&nbsp; <a href="docs/guide.md">Full guide</a>
</h3>

<p align="center">Demo login: <code>admin@hiredesk.demo</code> / <code>hiredesk-demo</code> · scripted agents, sample data, read-only settings</p>

<br>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/agent-team-dark.png"><img src="docs/screenshots/agent-team-light.png" alt="The HireDesk agent team working on a hire: the Coordinator hands each stage to a specialist and Posting waits for a person to approve"></picture></p>

<br>

## Why HireDesk

Hiring for many stores means the same work again and again: write the ad, post it on every portal, dig through applicants, email people, chase replies and find interview slots. **HireDesk** gives HR a team of AI agents that does that legwork, connected to the systems you already use, while **people make every hiring decision**.

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>✦ An agent team, not a chatbot</h3>
      A Coordinator and seven specialists take a role from JD to booked interview. You watch each one work, live, on a map of the hiring lifecycle.
    </td>
    <td width="33%" valign="top">
      <h3>✓ People stay in charge</h3>
      Every post, email and booking waits for approval. Only a recruiter shortlists. The agents never score, rank or reject anyone, and never filter on protected traits.
    </td>
    <td width="33%" valign="top">
      <h3>🔓 Open and yours</h3>
      MIT licensed, runs anywhere Python runs. Bring your own model (Claude, OpenAI, Gemini or a local one) and enter every key in Settings, never in the code.
    </td>
  </tr>
</table>

## ✨ Features

### Watch the team hire

- Brief the team in plain language: *"Hire fashion consultants for Indiranagar, Koramangala and HSR at ₹18,000–22,000 a month."*
- A live **lifecycle map** shows who is working, waiting for approval, done or blocked, with every tool call in the activity feed
- An **approvals inbox** pauses the run until someone with the right role says yes
- **Cost per run** in rupees, in total and per agent

### A pipeline built on evidence, not scores

- Every candidate is reviewed **against the job's requirements**: shown, partly shown or not shown, with the words that showed it and questions to ask
- Only a person can **shortlist**, mark interviewed or mark not proceeding
- The email thread, the booked interview and who moved each candidate, all in one place

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/pipeline-dark.png"><img src="docs/screenshots/pipeline-light.png" alt="Candidate pipeline with a booked interview and the email thread with the candidate"></picture></p>

### Job descriptions that stay fair

- A **JD library** of role templates the agents draft every ad from, one per store
- **Import a JD** from Naukri, a Word file or an old email; lines about gender, age, religion, caste, marital status or appearance are flagged before anything is saved
- Edit any draft before it's approved for the hiring system

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/jds-dark.png"><img src="docs/screenshots/jds-light.png" alt="The JD library with role templates and the template editor"></picture></p>

### Every Indian job portal, as a plugin

- **13 plugins:** Naukri, Indeed, LinkedIn, iimjobs, Hirist, apna, WorkIndia, foundit, Shine, Cutshort, Instahyre, Internshala and your careers page
- Each portal's **API fields** are entered by an HR admin in Settings; a practice mode lets you try posting safely
- Applications **sync back** from every board into the job's pipeline

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/boards-dark.png"><img src="docs/screenshots/boards-light.png" alt="Job-board plugins in Settings with Naukri, Indeed and LinkedIn connected"></picture></p>

### Your systems, connected in Settings

- **HRMS:** Keka, greytHR, Workday, Zoho Recruit or Darwinbox. Switch from one to another without code changes
- **Email:** Microsoft 365, Google Workspace or SMTP/IMAP. **Calendar:** Outlook or Google, with interviewers' free/busy
- **Sourcing:** your own talent pool, Naukri Resdex, and LinkedIn search strings a recruiter runs (never scraped)
- **AI model:** pick the provider and model; every key is write-only and never shown again

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/settings-dark.png"><img src="docs/screenshots/settings-light.png" alt="Settings with the AI model provider picker"></picture></p>

### 📱 Feels native on your phone

An Apple-style interface: a frosted header, segmented controls, grouped cards and chat-style email threads. Light and dark mode follow your device.

<p align="center">
  <img src="docs/screenshots/mobile-team-light.png" alt="The agent team on a phone" width="24%">
  &nbsp;
  <img src="docs/screenshots/mobile-pipeline-light.png" alt="A job's pipeline on a phone" width="24%">
  &nbsp;
  <img src="docs/screenshots/mobile-thread-dark.png" alt="An email thread with a candidate on a phone in dark mode" width="24%">
  &nbsp;
  <img src="docs/screenshots/mobile-settings-dark.png" alt="AI model settings on a phone in dark mode" width="24%">
</p>

## ✦ The agent team

A **Coordinator** plans each request and hands every stage to a specialist with only the tools it needs ([app/hr_agent/agents.py](app/hr_agent/agents.py)):

| Stage | Agent | What it does |
|---|---|---|
| 1 · JD | **Job Writer** | Drafts one ad per store from the JD library and checks each board's required fields and pay |
| 2 · Post | **Posting** | Creates the jobs in your HRMS and publishes them to every connected board |
| 3 · Source | **Sourcing** | Searches your talent pool and Resdex, writes a LinkedIn search, adds people to the pipeline |
| 4 · Review | **Reviewer** | Writes evidence against each requirement and questions to ask. No scores, no ranking |
| — | **You** | Shortlist in the Pipeline tab |
| 5 · Outreach | **Outreach** | Emails shortlisted candidates only, with the pay |
| 6 · Replies | **Inbox** | Reads replies (interested, question, declined, picked a time) and drafts the answers |
| 7 · Interview | **Scheduler** | Finds free slots in interviewers' calendars and books, moves or cancels interviews |

How it stays safe:

1. **Tools can't reach the outside world on their own.** Any tool that posts, spends credits, downloads a profile or messages a candidate only files a pending action; a person with the right role approves it.
2. **Fairness is enforced in code**, not just in the prompt: protected traits are blocked in searches, ads and JD imports, and only people move candidates between stages.
3. **Everything is audited:** who asked, which agent did what, who approved it. Keys never appear in the log.

## 🤖 AI models

The agents never call a model vendor directly. A router sends each call to the provider an HR admin picks in **Settings → AI model**; a change applies from the next run.

| Provider | How it connects | Key |
|---|---|---|
| **Anthropic Claude** (default) | Anthropic SDK, with prompt caching, effort levels and refusal fallback | Anthropic Console, or `ANTHROPIC_API_KEY` |
| **OpenAI** | OpenAI-compatible adapter | platform.openai.com, or `OPENAI_API_KEY` |
| **Google Gemini** | Gemini's OpenAI-compatible endpoint | Google AI Studio, or `GEMINI_API_KEY` |
| **Any OpenAI-compatible API** | Same adapter, at an address you enter: Azure OpenAI, Groq, Mistral, OpenRouter, DeepSeek, or a local Ollama / vLLM server | If the server needs one |

**Test connection** lists the provider's models, so it checks the key and the model name without spending tokens. The agents were built and checked on Claude: try another model on practice requests before real hiring. A whole hire on Claude Opus 5.5 costs about **₹55** (see the [guide](docs/guide.md#agent-console)).

## 🏗 How it fits together

```mermaid
flowchart LR
  HR[Recruiters & HR admins] -->|console| API[FastAPI backend]
  API --> COORD[Coordinator]
  COORD -->|delegate| SPEC[7 specialist agents]
  SPEC -->|tool calls| TOOLS[Tools + approval queue]
  COORD & SPEC -->|model calls| ROUTER[LLM router]
  ROUTER --> CLAUDE[Claude]
  ROUTER --> OAI[OpenAI · Gemini · OpenAI-compatible]
  TOOLS -->|after approval| C{Connectors}
  C --> HRMS[HRMS: Keka · greytHR · Workday · Zoho · Darwinbox]
  C --> BOARDS[13 job-board plugins]
  C --> SRC[Talent pool · Resdex]
  C --> MAIL[Email]
  C --> CAL[Calendar]
  TOOLS --> AUDIT[(Audit trail)]
```

Every action goes through one **tool registry** ([app/tools/registry.py](app/tools/registry.py)): inputs are validated, the caller's role is checked, actions that need approval wait in the queue, and everything is written to the audit trail. Connectors are swapped from Settings, so the agents don't change when your HRMS, mailbox or model does.

## 🚀 Quick start

Prerequisites: Python 3.11+.

```bash
git clone https://github.com/Arkabrata/HireDesk.git
cd HireDesk
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
LLM_PROVIDER=demo .venv/bin/uvicorn app.main:app --reload
```

Open http://localhost:8000. With no users yet, the sign-in page asks you to **create the first HR admin** (only from the computer running the server). Then:

1. Click **Hire for 3 stores** and watch the team work. Approve what it asks for.
2. Shortlist people in the **Pipeline** tab, then ask *"Email the shortlisted candidates and book interviews."*
3. When you're ready for a real model, restart without `LLM_PROVIDER=demo` and pick a provider in **Settings → AI model**.

Demo mode uses scripted decisions with the real tools, approvals and practice connectors, so you can see the whole flow without a key.

<details>
<summary><b>▲ Deploy on Vercel</b></summary>

<br>

The repo deploys to Vercel as one Python function ([vercel.json](vercel.json)). The live demo is connected to this repo, so every push to `main` redeploys it. For a public demo like the one above, set these production environment variables:

| Variable | Value |
|---|---|
| `DEMO_MODE` | `true`: scripted agents only, settings and users read-only, practice job boards connected |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | The demo login shown on the sign-in page |
| `SESSION_SECRET` | A long random value, so every server instance accepts the same sign-in |
| `DATA_DIR`, `SECRETS_DIR` | `/tmp/hiredesk/data`, `/tmp/hiredesk/secrets` |

Vercel runs short-lived instances that don't share memory, so runs, approvals and the pipeline live in each instance and the demo resets when Vercel scales it down. For real use, host it on one long-running server or move that state to Postgres or Redis (see the roadmap).

</details>

<details>
<summary><b>⚙️ Configuration</b> (environment variables)</summary>

<br>

Everything is optional. Keys are best entered in **Settings**; `.env` is for server options. See [.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `claude` | `claude` = the real model chosen in Settings; `demo` = scripted run with no model; `offline` = no model calls |
| `CLAUDE_MODEL`, `CLAUDE_EFFORT` | `claude-opus-5-5`, `medium` | Default Claude model and effort |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` | — | Used only when no key is saved in Settings |
| `USE_FAKE_CONNECTORS` | `true` | Practice HRMS, mailbox, calendar and Resdex with sample data until you connect real ones |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | — | First HR admin on a hosted server, where the setup page can't be used |
| `DATA_DIR`, `SECRETS_DIR` | `.data/`, `.secrets/` | Where users, JDs, drafts and the pipeline, and saved keys, are kept (both git-ignored) |
| `APPROVAL_WAIT_SECONDS` | `1800` | How long a run waits for an approval |
| `MAX_AGENT_STEPS` | `12` | Step limit per agent turn |
| `USD_TO_INR` | `88` | Exchange rate for showing model cost in rupees |
| `DEMO_MODE` | `false` | Public demo: scripted agents, read-only settings and users, practice boards |
| `SESSION_SECRET` | random per start | Signs sign-in cookies; set it when running more than one instance |
| `DEV_HEADER_AUTH` | `false` | Tests only. Never on a shared server |

</details>

<details>
<summary><b>🧪 Tests</b></summary>

<br>

```bash
.venv/bin/python -m pytest
```

129 tests, no network: they never call a real model, job board, HRMS, mailbox or calendar. They cover the agent loop, approvals, fairness guards, every connector against simulated APIs, the model adapter, sign-in, and a check that no API key is committed.

</details>

<details>
<summary><b>📖 More detail</b></summary>

<br>

The [guide](docs/guide.md) covers where keys are kept, sign-in, the hiring lifecycle, importing JDs, connecting each HRMS, adding a job-board plugin, and the code layout.

</details>

## 🧱 Tech stack

<p>
  <img src="https://img.shields.io/badge/Python-3776ab?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Pydantic-e92063?logo=pydantic&logoColor=white" alt="Pydantic">
  <img src="https://img.shields.io/badge/HTTPX-1f2937" alt="HTTPX">
  <img src="https://img.shields.io/badge/Claude_API-d97757?logo=anthropic&logoColor=white" alt="Claude API">
  <img src="https://img.shields.io/badge/OpenAI--compatible-412991" alt="OpenAI-compatible APIs">
  <img src="https://img.shields.io/badge/HTML_·_CSS_·_JS-no_build_step-e34f26?logo=html5&logoColor=white" alt="Plain HTML, CSS and JavaScript">
  <img src="https://img.shields.io/badge/pytest-0a9edc?logo=pytest&logoColor=white" alt="pytest">
</p>

## 🗺 Roadmap

- [x] Coordinator and seven specialist agents with a live lifecycle map
- [x] Approvals, audit trail and fairness guards
- [x] HRMS connectors, 13 job-board plugins, email and calendar connectors
- [x] Candidate pipeline with evidence-based reviews and interview booking
- [x] Claude, OpenAI, Gemini and OpenAI-compatible models
- [x] Apple-style UI with light and dark mode
- [ ] Postgres + pgvector storage, so runs and approvals survive restarts
- [ ] Google Workspace / Microsoft 365 single sign-on
- [ ] Inbox polling, so replies are handled as they arrive
- [ ] Keka job create/publish once Keka confirms the API; Resdex once Naukri shares its partner API
- [ ] WhatsApp outreach through the candidate assistant
- [ ] Dockerfile and one-click deploy

## 🤝 Contributing

Contributions are welcome! Read [CONTRIBUTING.md](CONTRIBUTING.md), add a job-board plugin or connector you use, and open a pull request. If HireDesk is useful to you, a ⭐ helps others find it.

## 📄 License

[MIT](LICENSE). Job-board, HRMS and model names are trademarks of their owners; HireDesk connects to them only through their official APIs.
