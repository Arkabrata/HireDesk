# HireDesk

An HR hiring assistant: a team of AI agents recruiters brief in plain language. It connects to your HRMS
(Keka, greytHR, Workday, Zoho Recruit, Darwinbox), posts jobs to Indian job portals through their APIs
(each portal is a plugin), searches your own talent pool and Naukri Resdex, emails candidates, answers
their replies and books interviews. People approve every post, email and booking, and only recruiters
shortlist.

![The agent team working on a hire: the Coordinator hands each stage to a specialist, and Posting waits for a person to approve](docs/screenshots/agent-team.png)

The sample data (a made-up fashion retailer, Saffron Street, with five Bengaluru stores) is for trying it
out; set your own company in Settings → Job boards → Company profile. Emails sign off with that name.

**No keys live in this repository.** Every key (the AI model, HRMS, job boards, email, calendar) is
entered by an HR admin in the console's Settings and kept on the server, outside the code.

## Screenshots

| | |
| --- | --- |
| **Candidate pipeline.** Each review shows evidence against the job's requirements, never a score. Only a person shortlists. | **Settings → AI model.** Pick Claude, OpenAI, Gemini or any OpenAI-compatible API; keys stay on the server. |
| ![Candidate pipeline with evidence for each requirement and Shortlist buttons](docs/screenshots/pipeline.png) | ![The AI model settings box with a provider picker, model and API key fields](docs/screenshots/settings-ai-model.png) |
| **Sign-in.** On first start the same page creates the first HR admin. | **Dark mode.** The console follows the system's light or dark setting. |
| ![The sign-in page](docs/screenshots/sign-in.png) | ![The agent console in dark mode](docs/screenshots/agent-team-dark.png) |

Screenshots use the built-in demo mode (`LLM_PROVIDER=demo`) and sample data, with Naukri, Indeed and LinkedIn
connected in practice mode.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest  # no network, never calls Claude
.venv/bin/uvicorn app.main:app --reload
```

1. Open http://localhost:8000. With no users yet, the sign-in page asks you to **create the first HR admin**.
   This works only on the computer running the server; on a hosted server, set `ADMIN_EMAIL` and
   `ADMIN_PASSWORD` in the environment before the first start instead.
2. Go to Settings → **AI model**, pick a provider and model, and paste its API key (see "Choosing the AI model").
   **Test connection** checks it without spending tokens. Until a key is saved, the console shows a banner and
   runs stop with a message saying where to add it.
3. Connect your HRMS, job boards, email and calendar in the other Settings sections. Practice connectors with
   sample data are used until you do (`USE_FAKE_CONNECTORS=true`).

`.env` is optional (copy `.env.example`); use it for server options, not for keys you can enter in Settings.
HR admins add recruiters and store managers under Settings → **Users** with a temporary password; they choose
their own on first sign-in.

### Where keys are kept

- Keys entered in Settings go to `.secrets/integrations.json` on the server (owner-only file permissions,
  git-ignored). In production, put them in a secret manager behind the same `SecretStore` interface
  (`app/integrations/store.py`).
- Keys are write-only: no API response, page or audit-log entry ever contains one.
- Settings has a box for every key: AI model (Claude, OpenAI, Gemini or another provider), Hiring system, Naukri Resdex, Email, Calendar and each
  job board. A key saved in Settings takes the place of the matching `.env` value without a restart.
- `.env`, `.secrets/` and `.data/` (users, JDs, pipeline) are git-ignored. `tests/test_llm_key.py` fails if a
  file that would be published contains something that looks like an Anthropic key.

### Choosing the AI model

Settings → **AI model** picks the provider and model the agents use. The change applies to the next model
call, with no restart. Each provider keeps its own key.

| Provider | How it connects | Key from |
| --- | --- | --- |
| Anthropic Claude (default) | Anthropic SDK: prompt caching, effort levels, refusal fallback | Anthropic Console, or `ANTHROPIC_API_KEY` |
| OpenAI | OpenAI-compatible adapter | platform.openai.com, or `OPENAI_API_KEY` |
| Google Gemini | Gemini's OpenAI-compatible endpoint | Google AI Studio, or `GEMINI_API_KEY` |
| Other OpenAI-compatible API | You enter the API address: Azure OpenAI, Groq, Mistral, OpenRouter, DeepSeek, or a local Ollama/vLLM server (`http://localhost:11434/v1`) | The provider, if it needs one |

- **Test connection** lists the provider's models, so it checks the key and the model name without spending tokens.
- Costs: Claude prices are built in. For other models, enter the input and output price per million tokens
  under "Cost tracking"; without them, runs show tokens but no cost.
- The agents were built and checked on Claude. Weaker models can stop early or misread tool results, so try
  a new model on practice requests first. Approvals still guard every post, email and booking whatever the model.
- With a non-Claude model, pasted JDs are structured by the rule-based parser instead of the model.

### Sign-in

- Passwords are hashed (scrypt, per-user salt); sign-in sets an HttpOnly, SameSite=Strict session cookie
  (12 hours). Five wrong passwords in 15 minutes pause sign-in for that email.
- Sessions are kept in memory, so restarting the server signs everyone out. In production keep users in
  Postgres and sessions in Redis, or switch to Google Workspace / Microsoft 365 sign-in.
- `DEV_HEADER_AUTH=true` lets scripts and tests act as a user with `X-User-Id` / `X-User-Role` headers. Never
  turn it on for a shared server.

### Agent console

```bash
LLM_PROVIDER=demo .venv/bin/uvicorn app.main:app --reload   # then open http://localhost:8000/console
```

The console shows the agent team working live: who is doing what, handoffs between agents, every tool
call, and an approvals inbox. The "Hiring lifecycle" map shows the Coordinator and seven specialists in
order, each wired to the systems it touches.

The console shows each run's model cost live, in total and per agent, priced from `app/llm/pricing.py`
(update that table when prices change; `USD_TO_INR` sets the rupee rate). `GET /hr/runs/{id}` returns the
same numbers. Measured on 1 Dec 2026 on Claude Opus 5.5 (one store, three shortlisted candidates, practice
mailbox and calendar):

| Run | Model calls | Cost |
| --- | --- | --- |
| Hire: JD, post, source, review | 22 | $0.33 (about ₹29) |
| Email shortlisted, handle replies, offer slots | 17 | $0.19 (about ₹17) |
| Read slot choices, book interviews | 12 | $0.11 (about ₹10) |
| **Whole lifecycle** | **51** | **$0.63 (about ₹55)** |

Reviewer is the most expensive agent (it writes evidence for every requirement), then Sourcing.

### The hiring lifecycle

| Stage | Agent | What it does | Systems |
| --- | --- | --- | --- |
| 1 · JD | Job Writer | Drafts ads from the JD library, checks each board's required fields and pay | JD library |
| 2 · Post | Posting | Creates the jobs in the HRMS, publishes to every connected board, closes them | HRMS, job-board plugins |
| 3 · Source | Sourcing | Searches the own talent pool and Resdex, writes a LinkedIn search, adds people to the job's pipeline | Talent pool, Resdex, LinkedIn |
| 4 · Review | Reviewer | Writes evidence against each requirement (shown / partly / not shown) and questions to ask. No scores, no ranking | Pipeline |
| — | **You** | Shortlist in the Pipeline tab. Only a person can shortlist, mark interviewed or mark not proceeding | |
| 5 · Outreach | Outreach | Emails shortlisted candidates only (approval first) | Email |
| 6 · Replies | Inbox | Reads replies, records interested / question / declined / chose a time, drafts answers (approval first) | Email |
| 7 · Interview | Scheduler | Finds free slots in interviewers' calendars, offers different times to each person, books, moves or cancels (approval first) | Calendar |

Start with "Hire …" for stages 1–4, shortlist in the **Pipeline** tab, then ask "Email the shortlisted
candidates and schedule interviews" for stages 5–7. The Pipeline tab shows each job's funnel, every
candidate's review evidence, the email thread, the booked interview and the history of who moved them.
Job drafts and the pipeline are saved in `.data/`, so a restart keeps them.

**Email and calendar** are connectors like the hiring system, set up by an HR admin in Settings:
Microsoft 365 (Graph `sendMail`, mailbox read, `getSchedule`, events), Google Workspace (Gmail API,
Calendar free/busy and events) or SMTP/IMAP for mail. The practice mailbox and calendars send nothing and
reply automatically, so you can try the flow safely. **Interviewers and hours** (Settings) sets who
interviews for which store, the working day and slot length; times are India time.

### Job descriptions

The console's **JDs** tab holds the role templates every job ad starts from. Recruiters add or edit roles
(no code changes; the agents pick them up straight away), or **Import a JD** by pasting one in: Claude splits
it into title, summary, responsibilities, requirements and pay, rewrites gendered titles, and lists every
line it left out (protected traits, boilerplate) so HR can decide. Saving a template or draft with a line
that refers to gender, age, religion, caste, marital status, health or looks is refused, line by line.
HR admins archive roles they no longer hire for. The **Drafts** list shows the full text of each ad the
agents drafted; edit it there before approving "Create jobs in Keka". Once a draft is a Keka job, it's locked.

Templates are saved in `.data/jd_library.json` (git-ignored); in production, Postgres.

### Connecting your hiring system (Keka, greytHR, Workday, ...)

Settings → **Hiring system** lists every connector. An HR admin opens one, enters its keys, runs **Test
connection**, then **Make active**. The agents use one hiring system at a time and switch the moment another
is made active; no restart, and the agents' code doesn't change. Keys are write-only and, until SSO sign-in
replaces the dev picker, can only be changed from the machine running the server.

| Connector | Creates jobs | Posts to boards | Closes jobs | Reads jobs | Adds candidates | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Practice | yes | yes | yes | yes | yes | Sample data, no keys |
| Keka Hire | hand-off | hand-off | hand-off | yes | yes | Paths from Keka's public API reference |
| greytHR Recruit | yes | hand-off | hand-off | yes | yes | Auth documented; Recruit paths to confirm |
| Workday Recruiting | hand-off | hand-off | hand-off | yes | yes | Paths to confirm for your tenant |
| Zoho Recruit | yes | hand-off | yes | yes | yes | Auth and modules documented; field names to confirm |
| Darwinbox | yes | hand-off | hand-off | yes | yes | Everything to confirm with Darwinbox |

"Hand-off" means the agent prepares the step and gives the recruiter a link to finish it in that system.
Each connector keeps its unconfirmed paths and field names in one block marked `SPEC` at the top of its file.

**Adding another HRMS** (SAP SuccessFactors, Oracle, BambooHR, an in-house system):

1. Copy `app/hiring/zoho_recruit.py` to `app/hiring/<name>.py`.
2. Implement `create_job`, `publish_job`, `close_job`, `list_jobs`, `add_candidate` and `test_connection`.
   Raise `VendorActionUnsupported("what to do", link)` for anything its API can't do.
3. Describe its settings in a `ConnectorSpec` (fields, which are secret, capabilities, setup steps).
4. Add the spec to `app/hiring/registry.py`. The Settings card, write-only keys, connection test and
   switching all come from that spec.
5. Add a request-shape test in `tests/test_integrations.py` against a simulated vendor.

Keka keys in `.env` still work as a fallback when no hiring system is active in Settings.

### Job boards (plugins)

HireDesk takes jobs from your hiring system and posts them to Indian job portals through each portal's API.
Every portal is a plugin in Settings → **Job boards**: open it, pick a mode, enter its API keys, **Connect**,
then **Test connection**. Each card also shows the portal's posting fields and which HireDesk field fills
each one.

| Plugin | API access | Connection fields |
| --- | --- | --- |
| Naukri, iimjobs, Hirist | Partner API (Zwayam Amplify), from your Naukri account manager | API address, API key, secret key, listing type |
| Indeed | Partner API (Job Sync, GraphQL), from Indeed's Partner Console | API address, client ID, client secret, employer ID |
| LinkedIn | Partner API (Job Posting API), via LinkedIn's partner programme | API address, client ID, client secret, company page ID |
| apna, WorkIndia, foundit, Shine, Cutshort, Instahyre, Internshala | API on request | API address, API key, and the endpoint paths from the portal's spec |
| Careers page | Built in | None |

Modes: **Practice** (sample data, no keys, nothing leaves the computer), **Sandbox** and **Production**. Keys are
write-only. "Use for new jobs" decides whether new job ads include a connected board by default. The **Company
profile** (name, website, careers page) is sent with every job; several portals require it.

On publish, each board is checked for its required fields; a board missing one is skipped with the reason, and
the rest still post. **Sync applications from all boards** pulls new applicants into the matching job in the
hiring system (once each); in production run `POST /hr/boards/sync` every 15 minutes. Closing a job takes it down
from every board.

Field names and endpoints are provisional until each portal shares its spec: they're in
`app/boards/catalog.py`, and for "API on request" portals the paths are settings on the card.

**Adding a portal:** add a `BoardPluginSpec` to `app/boards/catalog.py` with its connection fields, posting
fields (portal field name ← HireDesk field) and endpoints. Most portals need no code beyond that; one with an
unusual API gets a small class, like `IndeedBoard`.

`LLM_PROVIDER` options:

| Value | What runs |
| --- | --- |
| `claude` | Real agents on the provider and model chosen in Settings → AI model (Claude by default) |
| `demo` | No model: scripted decisions drive the real tools, approvals and events. For trying the console |
| `offline` | No model calls at all; chat returns a placeholder |

## How it hangs together

| Path | What it is |
| --- | --- |
| `app/agent/loop.py` | Agent loop: model turn, run tools, repeat. Handles refusals, `pause_turn`, truncated tool calls; emits live events |
| `app/hr_agent/agents.py` | The team: a Coordinator (`pipeline_overview`, `delegate`) and seven specialists (Job Writer, Posting, Sourcing, Reviewer, Outreach, Inbox, Scheduler), each with only its own tools |
| `app/hr_agent/lifecycle_tools.py` | Pipeline, review, email, reply and scheduling tools |
| `app/pipeline/` | Candidate pipeline per job (stages, human-only moves, message log) and interviewer settings |
| `app/messaging/` | Email (practice, Microsoft 365, Google Workspace, SMTP/IMAP) and calendar (practice, Microsoft 365, Google) connectors |
| `app/agent/events.py` | Run events, streamed to the console over SSE |
| `app/static/console.html` | The agent console |
| `app/llm/demo.py` | `DemoProvider` for `LLM_PROVIDER=demo` |
| `app/llm/router.py`, `app/llm/keys.py` | Sends each model call to the provider chosen in Settings; per-provider keys and model |
| `app/llm/openai_compat.py` | Adapter for any OpenAI-compatible Chat Completions API (OpenAI, Gemini, Azure, Groq, Ollama…) |
| `app/llm/gateway.py` | `LLMProvider` interface and `ClaudeProvider` (Claude Opus 5.5, effort `medium`, prompt caching, server-side refusal fallback) |
| `app/tools/registry.py` | Typed tools (Pydantic). Tools marked `needs_approval` only file a pending action |
| `app/approvals/` | Approval queue with per-tool approver role, and the audit trail |
| `app/hr_agent/tools.py` | Job, posting and sourcing tools; `prompt.py` holds the system prompt and fairness rules |
| `app/hiring/` | Hiring-system connectors (Keka, greytHR, Workday, Zoho Recruit, Darwinbox, practice) and their registry |
| `app/boards/` | Job-board plugins: catalogue (`catalog.py`), plugin engine, connections, application sync |
| `app/connectors/` | Sourcing connectors: Naukri Resdex, LinkedIn search builder |
| `app/talent_pool/search.py` | Own-pool search: consented candidates only, filtered, sorted by distance and recency, never scored |
| `app/guards/fairness.py` | Blocks searches, ads and messages that refer to protected traits |
| `app/main.py` | FastAPI: `/hr/runs` (team run, returns at once), `/hr/runs/{id}/events` (SSE), `/console`, `/hr/approvals…`, `/hr/audit`, and `/hr/chat` (single agent, for API or Slack use) |

In a team run, an agent that hits an approval pauses until someone decides (up to `APPROVAL_WAIT_SECONDS`,
default 30 minutes), then carries on. Who approves what: recruiters approve creating jobs, closing jobs, Resdex downloads, adding candidates,
sending emails and replies, offering slots and booking or changing interviews; only HR admins approve
`publish_jobs` (it spends board credits). The Scheduler never offers the same slot to two people and
re-checks the calendar before booking.

## Not done yet

- **Sign-in:** email and password with hashed passwords; add Google Workspace / Microsoft 365 SSO for production.
- **Storage:** conversations, runs, approvals, audit and talent pool are in memory, so a restart loses them and runs can't move between Cloud Run instances. Move to Cloud SQL Postgres + pgvector; long approval waits should resume from the database rather than hold a task in memory.
- **Keka:** job create/publish raise `VendorActionUnsupported` with a deep link until Keka confirms API endpoints; check the token call against the Keka sandbox.
- **Resdex:** `ResdexConnector` is a slot until Naukri shares the partner API.
- **Candidate assistant handoff:** `send_outreach` writes to an in-memory outbox; connect it to the WhatsApp candidate agent.
- **Inbox polling:** the Inbox agent reads replies when asked; add a scheduled job (or Graph/Gmail push notifications) so replies are handled as they arrive.
- **Email and calendar connectors** are tested against simulated APIs only; check each against a real tenant before use.
- **HR console UI** (React) and Cloud Run / Cloud Tasks deployment.
- **Model choice:** defaults to `claude-opus-5-5`. Other providers work through the OpenAI-compatible adapter but haven't been run end to end on real hiring requests; check each on practice requests first.

## License

MIT. See [LICENSE](LICENSE).
