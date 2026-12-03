"""HTTP API for the HR console. Run: uvicorn app.main:app --reload"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import uuid
from pathlib import Path
from collections import defaultdict
from dataclasses import asdict
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent.events import RunStore
from app.auth.users import SESSION_HOURS, UserStore
from app.agent.loop import run_turn
from app.approvals.audit import AuditLog
from app.approvals.queue import ApprovalError, ApprovalQueue, ApprovalStatus
from app.config import Settings
from app.hr_agent.agents import COORDINATOR_PROMPT, build_team
from app.hr_agent.prompt import SYSTEM_PROMPT
from app.hr_agent.services import Services, build_services, default_hiring, default_resdex
from app.connectors.base import ConnectorNotConfigured
from app.connectors.resdex import FakeResdex
from app.connectors.resdex_settings import ResdexSettings
from app.guards.fairness import protected_traits_in
from app.boards.catalog import PLUGINS
from app.boards.connections import BoardConnections, CompanyIn
from app.boards.sync import sync_applications
from app.pipeline.scheduling import SchedulingIn
from app.integrations.hiring_settings import ConnectorSettings, HiringSettings
from app.storage import JsonFileStore, JsonStore
from app.jd.importer import JDImporter
from app.jd.library import JDFairnessError, RoleTemplateIn
from app.integrations.store import LocalSecretStore, SecretStore
from app.hr_agent.tools import build_registry, check_draft
from app.llm.demo import DemoProvider
from app.llm.fake import OfflineProvider
from app.llm.gateway import ClaudeProvider, LLMProvider, MissingKeyError
from app.llm.keys import LLMSettings
from app.llm.openai_compat import OpenAICompatProvider, ProviderError
from app.llm.router import LLMRouter
from app.tools.registry import ToolContext, ToolError
from app.tools.roles import Actor, Role


class ChatIn(BaseModel):
    message: str
    session_id: str | None = None


class RunIn(BaseModel):
    message: str
    session_id: str | None = None


class ImportIn(BaseModel):
    text: str


class DraftEditIn(BaseModel):
    title: str | None = None
    summary: str | None = None
    responsibilities: list[str] | None = None
    requirements: list[str] | None = None
    pay_band: str | None = None
    key_skills: list[str] | None = None
    experience_min: int | None = Field(None, ge=0, le=30)
    experience_max: int | None = Field(None, ge=0, le=40)
    vacancies: int | None = Field(None, ge=1, le=200)
    show_salary: bool | None = None
    boards: list[str] | None = None


class StageIn(BaseModel):
    stage: Literal["shortlisted", "not_proceeding", "interviewed", "reviewed"]
    note: str = Field("", max_length=300)


class RejectIn(BaseModel):
    reason: str | None = None


SESSION_COOKIE = "ra_session"


def current_actor(request: Request) -> Actor:
    """The signed-in user, from the session cookie. With DEV_HEADER_AUTH on (tests and local scripts only),
    X-User-Id / X-User-Role headers are trusted instead."""
    if request.app.state.settings.dev_header_auth and request.headers.get("x-user-id"):
        try:
            role = Role(request.headers.get("x-user-role", "recruiter"))
        except ValueError:
            raise HTTPException(422, "Unknown role") from None
        stores = tuple(x for x in request.headers.get("x-user-stores", "").split(",") if x)
        return Actor(id=request.headers["x-user-id"], role=role, store_ids=stores)
    user = request.app.state.users.session_user(request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return Actor(id=user["email"], role=Role(user["role"]))


class SignInIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class UserIn(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field("", max_length=100)
    role: Role = Role.recruiter
    password: str = Field(max_length=200, description="Temporary password; they change it after signing in")


class SetupIn(BaseModel):
    email: str = Field(max_length=200)
    name: str = Field("", max_length=100)
    password: str = Field(max_length=200)


class LLMIn(BaseModel):
    provider: str | None = Field(None, max_length=40)
    model: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=300)
    api_key: str | None = Field(None, max_length=400)
    price_in: float | None = Field(None, description="USD per million input tokens, for cost tracking")
    price_out: float | None = Field(None, description="USD per million output tokens")


class UserPatch(BaseModel):
    name: str | None = None
    role: Role | None = None
    active: bool | None = None
    password: str | None = Field(None, max_length=200, description="Reset to a temporary password")


def _approval_view(a) -> dict[str, Any]:
    d = asdict(a)
    d["status"], d["approver_role"] = a.status.value, a.approver_role.value
    return d


LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def default_user_store(settings: Settings) -> JsonStore:
    return JsonFileStore(Path(settings.data_dir) / "users.json")


def default_secret_store(settings: Settings) -> SecretStore:
    return LocalSecretStore(Path(settings.secrets_dir) / "integrations.json")


def default_board_stores(settings: Settings) -> tuple[JsonStore, JsonStore]:
    """Company profile and cached board reference lists (not secret)."""
    return (JsonFileStore(Path(settings.data_dir) / "company_profile.json"), JsonFileStore(Path(settings.data_dir) / "board_lists.json"))


def create_app(settings: Settings | None = None, provider: LLMProvider | None = None, services: Services | None = None,
               secret_store: SecretStore | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    secrets = secret_store or default_secret_store(settings)
    llm_keys = LLMSettings(secrets, settings.claude_model)
    if provider is None and settings.demo_mode:
        provider = DemoProvider(settings.demo_delay_seconds)  # a public demo never calls a paid model
    if provider is None:
        # LLM_PROVIDER=claude (or live): the real model an HR admin picks in Settings → AI model.
        provider = {"offline": OfflineProvider, "demo": lambda: DemoProvider(settings.demo_delay_seconds)}.get(
            settings.llm_provider, lambda: LLMRouter(llm_keys, ClaudeProvider, OpenAICompatProvider, settings.claude_effort))()
    services = services or build_services(settings, BoardConnections(secrets, *default_board_stores(settings)))

    def use_hiring(connector, spec) -> None:
        if connector is None:
            services.hiring, services.hiring_id, services.hiring_name = default_hiring(settings)
        else:
            services.hiring, services.hiring_id, services.hiring_name = connector, spec.id, spec.name

    hiring_settings = HiringSettings(secrets, on_change=use_hiring)
    if hiring_settings.active_connector():
        use_hiring(*hiring_settings.active_connector())

    # Naukri Resdex: a key saved in Settings wins over RESDEX_* in the environment.
    def use_resdex(connector) -> None:
        services.resdex = connector if connector is not None else default_resdex(settings)[0]

    resdex_settings = ResdexSettings(secrets, use_resdex)
    if resdex_settings.saved():
        use_resdex(resdex_settings.connector())

    # Email and calendar: one active connector each; practice ones by default in development.
    from app.messaging.calendar import CALENDAR_CONNECTORS
    from app.messaging.email import EMAIL_CONNECTORS

    def use_mail(connector, spec) -> None:
        if connector is None and settings.use_fake_connectors:
            connector, spec = email_settings.build("practice"), EMAIL_CONNECTORS["practice"]
        services.mail, services.mail_name = connector, (spec.name if spec else "no mailbox")

    def use_calendar(connector, spec) -> None:
        if connector is None and settings.use_fake_connectors:
            connector, spec = calendar_settings.build("practice"), CALENDAR_CONNECTORS["practice"]
        services.calendar, services.calendar_name = connector, (spec.name if spec else "no calendar")

    email_settings = ConnectorSettings(secrets, use_mail, registry=EMAIL_CONNECTORS, prefix="email")
    calendar_settings = ConnectorSettings(secrets, use_calendar, registry=CALENDAR_CONNECTORS, prefix="calendar")
    use_mail(*(email_settings.active_connector() or (None, None)))
    use_calendar(*(calendar_settings.active_connector() or (None, None)))

    importer = JDImporter(model=provider.model, provider=provider) if hasattr(provider, "ready") and hasattr(type(provider), "client") else JDImporter()
    registry = build_registry()
    coordinator, _ = build_team(registry)
    runs = RunStore()
    run_tasks: set[asyncio.Task] = set()
    audit = AuditLog()
    approvals = ApprovalQueue(audit)
    sessions: dict[str, dict[str, Any]] = {}
    locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    app = FastAPI(title="HireDesk HR Agent", version="0.1.0")
    users = UserStore(default_user_store(settings), settings.session_secret)
    users.ensure_admin(settings.admin_email, settings.admin_password)
    app.state.users, app.state.settings = users, settings
    app.state.services, app.state.approvals, app.state.audit, app.state.runs = services, approvals, audit, runs
    app.state.hiring_settings = hiring_settings
    app.state.email_settings, app.state.calendar_settings = email_settings, calendar_settings

    if settings.demo_mode:
        # Practice job boards and a sample company, so "Hire for 3 stores" posts somewhere on first try.
        if not services.boards.company().get("name"):
            services.boards.save_company(CompanyIn(name="Saffron Street", website="https://www.example.com", careers_url="https://careers.example.com"))
        for bid in ("naukri", "indeed", "linkedin"):
            if not services.boards.saved(bid):
                services.boards.save(bid, {"mode": "practice"}, by="demo")

    DEMO_LOCKED = "This is the public demo, so settings, users and passwords can't be changed. Run HireDesk yourself to try them."

    # ---- sign-in ----

    def set_session(response: Any, token: str, request: Request) -> None:
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path="/")

    @app.post("/auth/login")
    async def login(body: SignInIn, request: Request) -> Any:
        from fastapi.responses import JSONResponse
        try:
            s = users.sign_in(body.email, body.password, request.client.host if request.client else "?")
        except PermissionError as e:
            audit.record(body.email.lower(), "auth.throttled")
            raise HTTPException(429, str(e)) from e
        except ValueError as e:
            audit.record(body.email.lower(), "auth.failed")
            raise HTTPException(401, str(e)) from e
        audit.record(s.email, "auth.signed_in")
        resp = JSONResponse({"user": users.public(users.get(s.email))})
        set_session(resp, s.token, request)
        return resp

    @app.post("/auth/logout")
    async def logout(request: Request) -> Any:
        from fastapi.responses import JSONResponse
        users.sign_out(request.cookies.get(SESSION_COOKIE))
        resp = JSONResponse({"signed_out": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.get("/auth/me")
    async def me(request: Request, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        u = users.get(actor.id)
        return {"user": users.public(u) if u else {"email": actor.id, "name": actor.id, "role": actor.role.value},
                "dev_header_auth": settings.dev_header_auth}

    @app.post("/auth/password")
    async def change_password(body: PasswordIn, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        if settings.demo_mode:
            raise HTTPException(403, DEMO_LOCKED)
        u = users.get(actor.id)
        if u is None:
            raise HTTPException(400, "This account can't change its password here.")
        from app.auth.users import verify_password
        if not verify_password(body.current, u["password"]):
            raise HTTPException(400, "Your current password is wrong.")
        try:
            users.set_password(actor.id, body.new)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "auth.password_changed")
        return {"changed": True}

    def is_local(request: Request) -> bool:
        return (request.client.host if request.client else "") in LOCAL_HOSTS

    @app.get("/auth/setup")
    async def setup_state(request: Request) -> dict[str, Any]:
        """First start with no users: the sign-in page offers to create the first HR admin."""
        if settings.demo_mode:
            # The demo account is public on purpose; it can't change anything that matters.
            return {"needs_setup": False, "allowed": False, "demo_login": {"email": settings.admin_email, "password": settings.admin_password}}
        return {"needs_setup": users.empty(), "allowed": users.empty() and is_local(request)}

    @app.post("/auth/setup", status_code=201)
    async def first_admin(body: SetupIn, request: Request) -> Any:
        from fastapi.responses import JSONResponse
        if settings.demo_mode:
            raise HTTPException(403, DEMO_LOCKED)
        if not users.empty():
            raise HTTPException(409, "This server already has an HR admin. Sign in instead.")
        if not is_local(request):
            # Anyone who reaches a fresh server could otherwise claim it.
            raise HTTPException(403, "Create the first HR admin on the computer running the server, or set ADMIN_EMAIL and ADMIN_PASSWORD before starting it.")
        try:
            users.create(body.email, body.name or "Admin", Role.hr_admin, body.password)
            s = users.sign_in(body.email, body.password, request.client.host if request.client else "?")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(s.email, "auth.first_admin_created")
        resp = JSONResponse({"user": users.public(users.get(s.email))}, status_code=201)
        set_session(resp, s.token, request)
        return resp

    @app.get("/login", include_in_schema=False)
    async def login_page() -> FileResponse:
        return FileResponse(Path(__file__).parent / "static" / "login.html", media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/console")

    # ---- users (HR admins) ----

    def admin_only(actor: Actor = Depends(current_actor)) -> Actor:
        if not actor.role.at_least(Role.hr_admin):
            raise HTTPException(403, "Only HR admins can manage users")
        return actor

    @app.get("/hr/settings/users")
    async def list_users(actor: Actor = Depends(admin_only)) -> list[dict[str, Any]]:
        return users.list()

    @app.post("/hr/settings/users", status_code=201)
    async def add_user(body: UserIn, actor: Actor = Depends(admin_only)) -> dict[str, Any]:
        if settings.demo_mode:
            raise HTTPException(403, DEMO_LOCKED)
        try:
            u = users.create(body.email, body.name, body.role, body.password, must_change=True)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "user.created", email=u["email"], role=u["role"])
        return u

    @app.patch("/hr/settings/users/{email}")
    async def edit_user(email: str, body: UserPatch, actor: Actor = Depends(admin_only)) -> dict[str, Any]:
        if settings.demo_mode:
            raise HTTPException(403, DEMO_LOCKED)
        try:
            u = users.update(email, role=body.role, active=body.active, name=body.name)
            if body.password:
                users.set_password(email, body.password, must_change=True)
                users.end_sessions(email.lower())
        except KeyError:
            raise HTTPException(404, f"No user {email}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "user.updated", email=email.lower(), role=body.role.value if body.role else None,
                     active=body.active, password_reset=bool(body.password))
        return u

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/hr/chat")
    async def chat(body: ChatIn, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        session_id = body.session_id or f"ses_{uuid.uuid4().hex[:12]}"
        session = sessions.setdefault(session_id, {"owner": actor.id, "messages": []})
        if session["owner"] != actor.id:
            raise HTTPException(403, "This conversation belongs to someone else")
        async with locks[session_id]:  # one agent turn per conversation at a time
            session["messages"].append({"role": "user", "content": body.message})
            audit.record(actor.id, "chat.message", session_id=session_id)
            try:
                turn = await run_turn(provider, registry, SYSTEM_PROMPT, session["messages"],
                                      ToolContext(actor, services, approvals), settings.max_agent_steps)
            except (MissingKeyError, ProviderError) as e:
                if session["messages"] and session["messages"][-1].get("role") == "user":
                    session["messages"].pop()
                raise HTTPException(503 if isinstance(e, MissingKeyError) else 502, str(e)) from e
        return {"session_id": session_id, "reply": turn.reply, "stop_reason": turn.stop_reason, "tool_calls": turn.tool_calls,
                "pending_approvals": [c["pending_approval_id"] for c in turn.tool_calls if c["pending_approval_id"]]}

    # ---- agent team runs, watched live from the console ----

    @app.post("/hr/runs/stream")
    async def start_run_streamed(body: RunIn, actor: Actor = Depends(current_actor)) -> StreamingResponse:
        """Start a run and stream its events in the same response. On serverless hosts this keeps the run
        and its events on one instance for as long as the request is open."""
        started = await start_run(body, actor)
        run = runs.get(started["run_id"])

        async def sse():
            first = {"seq": -1, "type": "run_created", "run_id": run.id, "session_id": started["session_id"]}
            yield f"event: run_created\ndata: {json.dumps(first)}\n\n"
            async for e in run.stream(-1):
                yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e, default=str, ensure_ascii=False)}\n\n"

        return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/hr/runs", status_code=202)
    async def start_run(body: RunIn, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        session_id = body.session_id or f"ses_{uuid.uuid4().hex[:12]}"
        session = sessions.setdefault(session_id, {"owner": actor.id, "messages": []})
        if session["owner"] != actor.id:
            raise HTTPException(403, "This conversation belongs to someone else")
        if locks[session_id].locked():
            raise HTTPException(409, "This conversation already has a run in progress")
        run = runs.create(session_id, actor.id, body.message)
        audit.record(actor.id, "run.started", run_id=run.id, session_id=session_id)

        async def go() -> None:
            async with locks[session_id]:
                session["messages"].append({"role": "user", "content": body.message})
                ctx = ToolContext(actor, services, approvals, agent="coordinator", run=run,
                                  approval_wait=settings.approval_wait_seconds, llm=provider, max_steps=settings.max_agent_steps)
                await run.emit("run_started", request=body.message, session_id=session_id, usd_to_inr=settings.usd_to_inr)
                try:
                    turn = await run_turn(provider, coordinator, COORDINATOR_PROMPT, session["messages"], ctx, settings.max_agent_steps)
                    await run.emit("reply", agent="coordinator", text=turn.reply)
                    await run.finish("done", turn.reply)
                except (MissingKeyError, ProviderError) as e:
                    if session["messages"] and session["messages"][-1].get("role") == "user" and session["messages"][-1].get("content") == body.message:
                        session["messages"].pop()  # let them ask again once the model is set up
                    await run.emit("error", message=str(e))
                    await run.finish("failed")
                except Exception as e:  # report, don't hide: the console shows it
                    await run.emit("error", message=f"{type(e).__name__}: {e}")
                    await run.finish("failed")
                    raise

        task = asyncio.create_task(go())
        run_tasks.add(task)
        task.add_done_callback(run_tasks.discard)
        return {"run_id": run.id, "session_id": session_id, "events_url": f"/hr/runs/{run.id}/events"}

    def _own_run(run_id: str, actor: Actor):
        run = runs.get(run_id)
        if run is None:
            raise HTTPException(404, f"No run {run_id}")
        if run.owner != actor.id and not actor.role.at_least(Role.hr_admin):
            raise HTTPException(403, "Not your run")
        return run

    @app.get("/hr/runs/{run_id}")
    async def get_run(run_id: str, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        run = _own_run(run_id, actor)
        return {"run_id": run.id, "status": run.status, "reply": run.reply, "request": run.request, "events": len(run.events),
                "usage": {"total": run.usage_totals(), "by_agent": run.usage, "usd_to_inr": settings.usd_to_inr}}

    @app.get("/hr/runs/{run_id}/events")
    async def run_events(run_id: str, after: int = -1, actor: Actor = Depends(current_actor)) -> StreamingResponse:
        run = _own_run(run_id, actor)

        async def sse():
            async for e in run.stream(after):
                yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e, default=str, ensure_ascii=False)}\n\n"

        return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---- JD library ----

    def recruiter(actor: Actor = Depends(current_actor)) -> Actor:
        if not actor.role.at_least(Role.recruiter):
            raise HTTPException(403, "Only recruiters and HR admins can change JDs")
        return actor

    def fairness_error(e: JDFairnessError) -> HTTPException:
        return HTTPException(422, {"message": "Some lines refer to protected traits. Rewrite or remove them, then save again.",
                                   "issues": [i.model_dump() for i in e.issues]})

    library = services.role_templates

    @app.get("/hr/jd/templates")
    async def list_templates(include_archived: bool = False, actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        return [t.model_dump() for t in library.list(include_archived)]

    @app.post("/hr/jd/templates", status_code=201)
    async def create_template(body: RoleTemplateIn, actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        try:
            t = library.create(body, by=actor.id)
        except JDFairnessError as e:
            raise fairness_error(e) from e
        audit.record(actor.id, "jd.template.created", template_id=t.id, title=t.title)
        return t.model_dump()

    @app.put("/hr/jd/templates/{template_id}")
    async def update_template(template_id: str, body: RoleTemplateIn, actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        try:
            t = library.update(template_id, body, by=actor.id)
        except KeyError:
            raise HTTPException(404, f"No template {template_id}") from None
        except JDFairnessError as e:
            raise fairness_error(e) from e
        audit.record(actor.id, "jd.template.updated", template_id=t.id)
        return t.model_dump()

    @app.post("/hr/jd/templates/{template_id}/{action}")
    async def archive_template(template_id: str, action: str, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        if action not in {"archive", "restore"}:
            raise HTTPException(404, "Unknown action")
        if not actor.role.at_least(Role.hr_admin):
            raise HTTPException(403, "Only HR admins can archive or restore role templates")
        try:
            t = library.set_archived(template_id, action == "archive", by=actor.id)
        except KeyError:
            raise HTTPException(404, f"No template {template_id}") from None
        audit.record(actor.id, f"jd.template.{action}d", template_id=template_id)
        return t.model_dump()

    @app.post("/hr/jd/import")
    async def import_jd(body: ImportIn, actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        try:
            result = await importer.parse(body.text)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "jd.imported", source=result["source"], flagged=len(result["flagged"]), cost_usd=result["cost_usd"])
        return result

    def draft_view(d: dict[str, Any]) -> dict[str, Any]:
        tpl = library.get(d["role_template"]) or {}
        names = {b: PLUGINS[b].name for b in {*d.get("boards", []), *(d.get("postings") or {})} if b in PLUGINS}
        return {**d, "role_title": tpl.get("title", d["role_template"]), "locked": bool(d.get("hr_job_id")), "board_names": names}

    @app.get("/hr/jd/drafts")
    async def list_drafts(actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        drafts = sorted(services.job_drafts.values(), key=lambda d: d.get("created_at", ""), reverse=True)
        return [draft_view(d) for d in drafts]

    @app.put("/hr/jd/drafts/{draft_id}")
    async def edit_draft(draft_id: str, body: DraftEditIn, actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        d = services.job_drafts.get(draft_id)
        if d is None:
            raise HTTPException(404, f"No draft {draft_id}")
        if d.get("hr_job_id"):
            raise HTTPException(409, f"This ad is already job {d['hr_job_id']} in {d.get('hr_system_name') or services.hiring_name}. Edit it there.")
        changes = body.model_dump(exclude_none=True)
        if "boards" in changes:
            bad = [b for b in changes["boards"] if b not in PLUGINS or b not in services.boards.enabled()]
            if bad or not changes["boards"]:
                raise HTTPException(422, {"message": f"Pick at least one connected board. Not connected: {', '.join(bad) or 'none picked'}", "issues": []})
        for k in ("responsibilities", "requirements", "key_skills"):
            if k in changes:
                changes[k] = [x.strip() for x in changes[k] if x.strip()]
        texts = [(k, t) for k, v in changes.items() if k != "boards" and isinstance(v, (str, list)) for t in ([v] if isinstance(v, str) else v)]
        issues = [{"field": k, "text": t, "traits": protected_traits_in(t)} for k, t in texts if protected_traits_in(t)]
        lo, hi = changes.get("experience_min", d.get("experience_min", 0)), changes.get("experience_max", d.get("experience_max", 0))
        if lo is not None and hi is not None and hi < lo:
            raise HTTPException(422, {"message": "Maximum experience must be at least the minimum.", "issues": []})
        if issues:
            raise HTTPException(422, {"message": "Some lines refer to protected traits. Rewrite or remove them, then save again.", "issues": issues})
        d.update(changes)
        d["edited_by"] = actor.id
        check_draft(d, ToolContext(actor, services, approvals))
        services.persist()
        audit.record(actor.id, "jd.draft.edited", draft_id=draft_id, fields=sorted(changes))
        return draft_view(d)

    # ---- integration settings (HR admins) ----

    def settings_reader(actor: Actor = Depends(current_actor)) -> Actor:
        if not actor.role.at_least(Role.hr_admin):
            raise HTTPException(403, "Only HR admins can see integration settings")
        return actor

    def settings_writer(request: Request, actor: Actor = Depends(settings_reader)) -> Actor:
        if settings.demo_mode:
            raise HTTPException(403, DEMO_LOCKED)
        # Dev sign-in lets anyone claim HR admin, so changes are accepted only from this machine.
        # TODO: once SSO is wired, check the SSO session instead and drop this host check.
        if settings.dev_header_auth and (request.client.host if request.client else "") not in LOCAL_HOSTS:
            raise HTTPException(403, "Until SSO sign-in is set up, integration keys can only be changed on the server itself.")
        return actor

    @app.get("/hr/settings/integrations")
    async def get_integrations(request: Request, actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        local = (not settings.dev_header_auth or (request.client.host if request.client else "") in LOCAL_HOSTS)
        return {"can_edit": local, "hiring_system": {"id": services.hiring_id, "name": services.hiring_name}}

    # ---- AI model key (HR admins) ----

    def llm_view() -> dict[str, Any]:
        ready = provider.ready() if hasattr(provider, "ready") else True
        return {"model": getattr(provider, "model", None) or "", **(llm_keys.view() if isinstance(provider, LLMRouter) else
                {k: v for k, v in llm_keys.view().items() if k != "model"}), "mode": settings.llm_provider,
                "ready": ready, "uses_key": hasattr(provider, "check"), "switchable": isinstance(provider, LLMRouter)}

    @app.get("/hr/settings/llm")
    async def get_llm(request: Request, actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        local = (not settings.dev_header_auth or is_local(request))
        return {**llm_view(), "can_edit": local}

    @app.put("/hr/settings/llm")
    async def save_llm(body: LLMIn, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            v = llm_keys.update(body.model_dump(exclude_unset=True), by=actor.id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "integration.llm.saved", provider=v["provider"], model=v["model"], key_changed=bool(body.api_key))  # never the key
        return llm_view()

    @app.post("/hr/settings/llm/test")
    async def test_llm(actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        if not hasattr(provider, "check"):
            return {"ok": True, "message": f"This server runs with LLM_PROVIDER={settings.llm_provider}, so no key is used."}
        r = await provider.check()
        audit.record(actor.id, "integration.llm.tested", ok=r["ok"], message=r["message"])
        return r

    @app.delete("/hr/settings/llm")
    async def delete_llm(provider_id: str | None = None, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        from app.llm.keys import PROVIDERS
        if provider_id is not None and provider_id not in PROVIDERS:
            raise HTTPException(404, f"No provider {provider_id}")
        llm_keys.delete_key(provider_id)
        audit.record(actor.id, "integration.llm.removed", provider=provider_id or llm_keys.spec().id)
        return llm_view()

    # ---- Naukri Resdex (HR admins) ----

    def resdex_view() -> dict[str, Any]:
        r = services.resdex
        in_use = ("settings" if resdex_settings.saved() else "environment") if r is not None and not isinstance(r, FakeResdex) \
            else "practice" if isinstance(r, FakeResdex) else "none"
        return {**resdex_settings.view(), "in_use": in_use}

    @app.get("/hr/settings/resdex")
    async def get_resdex(request: Request, actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        return {**resdex_view(), "can_edit": not settings.dev_header_auth or is_local(request)}

    @app.put("/hr/settings/resdex")
    async def save_resdex(body: dict[str, Any], actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            resdex_settings.save(body, by=actor.id)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "integration.resdex.saved")  # never the key
        return resdex_view()

    @app.post("/hr/settings/resdex/test")
    async def test_resdex(actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        r = services.resdex
        if r is None:
            out = {"ok": False, "message": "No Resdex key yet. Save the key and API address Naukri gave you."}
        elif isinstance(r, FakeResdex):
            out = {"ok": True, "message": "Using practice profiles. Save Naukri's key and API address to search real Resdex."}
        else:
            try:
                previews = await r.search({"city": "Bengaluru"}, ["retail"])
                out = {"ok": True, "message": f"Connected. A test search returned {len(previews)} profiles."}
            except ConnectorNotConfigured as e:
                out = {"ok": False, "message": f"Saved, but HireDesk can't search Resdex yet: {e}."}
            except Exception as e:  # report the vendor's answer, never the key
                out = {"ok": False, "message": f"Resdex didn't answer as expected ({type(e).__name__}). Check the key and API address."}
        audit.record(actor.id, "integration.resdex.tested", ok=out["ok"], message=out["message"])
        return out

    @app.delete("/hr/settings/resdex")
    async def delete_resdex(actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        resdex_settings.delete()
        audit.record(actor.id, "integration.resdex.removed")
        return resdex_view()

    # ---- job-board plugins ----

    def board_error(e: Exception) -> HTTPException:
        if isinstance(e, KeyError):
            return HTTPException(404, f"No job board {e.args[0]}")
        return HTTPException(400, str(e))

    @app.get("/hr/boards")
    async def boards_brief(actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        """For everyone: which boards exist and which are connected (no settings)."""
        return [{"id": b["id"], "name": b["name"], "audience": b["audience"], "connected": b["connected"], "default": b["default"]}
                for b in services.boards.view()["boards"]]

    @app.get("/hr/settings/boards")
    async def boards_settings(request: Request, actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        return {**services.boards.view(), "can_edit": (not settings.dev_header_auth or (request.client.host if request.client else "") in LOCAL_HOSTS)}

    @app.put("/hr/settings/boards/{bid}")
    async def save_board(bid: str, body: dict[str, Any], actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            view = services.boards.save(bid, body, by=actor.id)
        except (KeyError, ValueError) as e:
            raise board_error(e) from e
        audit.record(actor.id, "board.connected", board=bid, mode=view["mode"])  # never the keys
        return view

    @app.post("/hr/settings/boards/{bid}/test")
    async def test_board(bid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            result = await services.boards.test(bid)
        except (KeyError, ValueError) as e:
            raise board_error(e) from e
        audit.record(actor.id, "board.tested", board=bid, ok=result["ok"], message=result["message"])
        return result

    @app.post("/hr/settings/boards/{bid}/default")
    async def board_default(bid: str, body: dict[str, bool], actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            services.boards.set_default(bid, bool(body.get("on")))
        except (KeyError, ValueError) as e:
            raise board_error(e) from e
        return next(b for b in services.boards.view()["boards"] if b["id"] == bid)

    @app.delete("/hr/settings/boards/{bid}")
    async def disconnect_board(bid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            services.boards.disconnect(bid)
        except KeyError as e:
            raise board_error(e) from e
        audit.record(actor.id, "board.disconnected", board=bid)
        return next(b for b in services.boards.view()["boards"] if b["id"] == bid)

    @app.put("/hr/settings/company")
    async def save_company(body: CompanyIn, actor: Actor = Depends(settings_writer)) -> dict[str, str]:
        out = services.boards.save_company(body)
        audit.record(actor.id, "company.updated")
        return out

    @app.post("/hr/settings/boards/{bid}/lists")
    async def refresh_board_lists(bid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            data = await services.boards.refresh_lists(bid)
        except (KeyError, ValueError) as e:
            raise board_error(e) from e
        return {"fetched_at": data["fetched_at"], "source": data["source"], "counts": {k: len(v) for k, v in data["lists"].items()}}

    @app.get("/hr/boards/{bid}/lists")
    async def board_lists(bid: str, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        return services.boards.lists(bid)

    @app.post("/hr/boards/sync")
    async def sync_boards(actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        result = await sync_applications(services)
        services.persist()
        audit.record(actor.id, "boards.synced", new_applications=result["new_applications"], errors=len(result["errors"]))
        return result

    # ---- candidate pipeline ----

    @app.get("/hr/pipeline")
    async def pipeline_jobs(actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        out = []
        for ref, d in sorted(services.job_drafts.items(), key=lambda kv: kv[1].get("created_at", ""), reverse=True):
            counts = services.pipeline.counts(ref)
            out.append({"draft_id": ref, "title": d["title"], "location": d["location"], "in_hiring_system": bool(d.get("hr_job_id")),
                        "total": sum(counts.values()), "counts": counts})
        return out

    @app.get("/hr/pipeline/{draft_id}")
    async def pipeline_job(draft_id: str, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        from app.pipeline.store import STAGE_LABEL, STAGES
        d = services.job_drafts.get(draft_id)
        if d is None:
            raise HTTPException(404, f"No job ad {draft_id}")
        return {"draft_id": draft_id, "title": d["title"], "location": d["location"], "requirements": d["requirements"],
                "stages": [{"id": x, "label": STAGE_LABEL[x]} for x in STAGES], "counts": services.pipeline.counts(draft_id),
                "candidates": services.pipeline.candidates(draft_id)}

    @app.put("/hr/pipeline/{draft_id}/{candidate_id}")
    async def set_stage(draft_id: str, candidate_id: str, body: StageIn, actor: Actor = Depends(recruiter)) -> dict[str, Any]:
        """Recruiters' decisions: shortlist, not proceeding, interviewed (or back to reviewed)."""
        try:
            c = services.pipeline.move(draft_id, candidate_id, body.stage, by=actor.id, note=body.note, human=True)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        audit.record(actor.id, f"pipeline.{body.stage}", draft_id=draft_id, candidate_id=candidate_id)
        return c

    # ---- email and calendar connectors (one active of each) ----

    def connector_routes(kind: str, cs: ConnectorSettings) -> None:
        def err(e: Exception) -> HTTPException:
            return HTTPException(404, f"No connector {e.args[0]}") if isinstance(e, KeyError) else HTTPException(400, str(e))

        def in_use() -> dict[str, str]:
            name = services.mail_name if kind == "email" else services.calendar_name
            return {"name": name}

        @app.get(f"/hr/settings/{kind}", name=f"{kind}_list")
        async def _list(actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
            return {"connectors": cs.view(), "active": cs.active_id(), "in_use": in_use(), "can_edit": True}

        @app.put(f"/hr/settings/{kind}/{{cid}}", name=f"{kind}_save")
        async def _save(cid: str, body: dict[str, Any], actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
            try:
                v = cs.save(cid, body, by=actor.id)
            except (KeyError, ValueError) as e:
                raise err(e) from e
            audit.record(actor.id, f"integration.{kind}.saved", connector=cid)
            return v

        @app.post(f"/hr/settings/{kind}/{{cid}}/test", name=f"{kind}_test")
        async def _test(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
            try:
                r = await cs.test(cid)
            except (KeyError, ValueError) as e:
                raise err(e) from e
            audit.record(actor.id, f"integration.{kind}.tested", connector=cid, ok=r["ok"], message=r["message"])
            return r

        @app.post(f"/hr/settings/{kind}/{{cid}}/activate", name=f"{kind}_activate")
        async def _activate(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
            try:
                cs.activate(cid)
            except (KeyError, ValueError) as e:
                raise err(e) from e
            audit.record(actor.id, f"integration.{kind}.activated", connector=cid)
            return {"active": cid, "in_use": in_use()}

        @app.delete(f"/hr/settings/{kind}/{{cid}}", name=f"{kind}_disconnect")
        async def _disconnect(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
            try:
                cs.disconnect(cid)
            except KeyError as e:
                raise err(e) from e
            audit.record(actor.id, f"integration.{kind}.disconnected", connector=cid)
            return {"active": cs.active_id(), "in_use": in_use()}

    connector_routes("email", email_settings)
    connector_routes("calendar", calendar_settings)

    @app.get("/hr/settings/scheduling")
    async def get_scheduling(actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        from app.data import seed
        return {**services.scheduling.data, "stores": [{"id": x["id"], "name": x["name"], "area": x["area"]} for x in seed.STORES]}

    @app.put("/hr/settings/scheduling")
    async def put_scheduling(body: SchedulingIn, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            out = services.scheduling.update(body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        audit.record(actor.id, "scheduling.updated", interviewers=len(body.interviewers))
        return out

    # ---- hiring system (HRMS/ATS) connectors ----

    def hiring_error(e: Exception) -> HTTPException:
        if isinstance(e, KeyError):
            return HTTPException(404, f"No connector {e.args[0]}")
        return HTTPException(400, str(e))

    @app.get("/hr/settings/hiring")
    async def list_hiring(request: Request, actor: Actor = Depends(settings_reader)) -> dict[str, Any]:
        local = (not settings.dev_header_auth or (request.client.host if request.client else "") in LOCAL_HOSTS)
        return {"connectors": hiring_settings.view(), "active": hiring_settings.active_id(), "can_edit": local,
                "in_use": {"id": services.hiring_id, "name": services.hiring_name}}

    @app.put("/hr/settings/hiring/{cid}")
    async def save_hiring(cid: str, body: dict[str, Any], actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            view = hiring_settings.save(cid, body, by=actor.id)
        except (KeyError, ValueError) as e:
            raise hiring_error(e) from e
        audit.record(actor.id, "integration.hiring.saved", connector=cid)  # never the values
        return view

    @app.post("/hr/settings/hiring/{cid}/test")
    async def test_hiring(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            result = await hiring_settings.test(cid)
        except (KeyError, ValueError) as e:
            raise hiring_error(e) from e
        audit.record(actor.id, "integration.hiring.tested", connector=cid, ok=result["ok"], message=result["message"])
        return result

    @app.post("/hr/settings/hiring/{cid}/activate")
    async def activate_hiring(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            hiring_settings.activate(cid)
        except (KeyError, ValueError) as e:
            raise hiring_error(e) from e
        audit.record(actor.id, "integration.hiring.activated", connector=cid)
        return {"active": cid, "in_use": {"id": services.hiring_id, "name": services.hiring_name}}

    @app.delete("/hr/settings/hiring/{cid}")
    async def disconnect_hiring(cid: str, actor: Actor = Depends(settings_writer)) -> dict[str, Any]:
        try:
            hiring_settings.disconnect(cid)
        except KeyError as e:
            raise hiring_error(e) from e
        audit.record(actor.id, "integration.hiring.disconnected", connector=cid)
        return {"active": hiring_settings.active_id(), "in_use": {"id": services.hiring_id, "name": services.hiring_name}}

    @app.get("/console", include_in_schema=False)
    async def console(request: Request) -> Any:
        if not settings.dev_header_auth and users.session_user(request.cookies.get(SESSION_COOKIE)) is None:
            return RedirectResponse("/login")
        return FileResponse(Path(__file__).parent / "static" / "console.html", media_type="text/html; charset=utf-8",
                            headers={"Cache-Control": "no-store"})  # always serve the current console

    @app.get("/hr/system")
    async def system_info(actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        """What the console shows everyone: which hiring system the agents use."""
        return {"hiring_system": {"id": services.hiring_id, "name": services.hiring_name},
                "boards_connected": services.boards.connected(), "mail": services.mail_name, "calendar": services.calendar_name,
                "llm_ready": provider.ready() if hasattr(provider, "ready") else True, "demo": settings.demo_mode}

    @app.get("/hr/approvals")
    async def list_approvals(status: ApprovalStatus | None = ApprovalStatus.pending, actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        return [_approval_view(a) for a in approvals.list(status)]

    @app.post("/hr/approvals/{approval_id}/approve")
    async def approve(approval_id: str, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        try:
            action = approvals.claim(approval_id, actor)
        except ApprovalError as e:
            raise HTTPException(e.status_code, str(e)) from e
        origin_run, origin_agent = approvals.origin(approval_id)
        try:
            ctx = ToolContext(actor, services, approvals, agent=origin_agent, run=origin_run)
            result = await registry.run_approved(action.tool_name, action.args, ctx)
            approvals.settle(action, actor, result=result)
        except ToolError as e:
            approvals.settle(action, actor, error=str(e))
        return _approval_view(action)

    @app.post("/hr/approvals/{approval_id}/reject")
    async def reject(approval_id: str, body: RejectIn, actor: Actor = Depends(current_actor)) -> dict[str, Any]:
        try:
            return _approval_view(approvals.reject(approval_id, actor, body.reason))
        except ApprovalError as e:
            raise HTTPException(e.status_code, str(e)) from e

    @app.get("/hr/audit")
    async def audit_trail(actor: Actor = Depends(current_actor)) -> list[dict[str, Any]]:
        if not actor.role.at_least(Role.hr_admin):
            raise HTTPException(403, "HR admins only")
        return [asdict(e) for e in audit.events()]

    return app


app = create_app()
