"""Loopback-only HTTP/WebSocket API with a per-launch browser capability."""

import asyncio
import hashlib
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from smok.connections.errors import NativeConnectionError
from smok.gui.attention import attach_attention, choice, choice_path, for_page, tell_desktop
from smok.gui.history import share_projection
from smok.gui.service import MAX_STEPS, Service
from smok.gui.verification import load_notes, save_notes
from smok.state import state_path, write_json
from smok.team.worktrees import initialize_repository, repository_status
from smok.tools.files import ToolError


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Body):
    token: str = Field(max_length=100)


class OpenSession(Body):
    resume: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=200)


class Action(Body):
    action: Literal[
        "prompt",
        "reload",
        "compact",
        "review",
        "handoff",
        "skill",
        "recipe",
        "command",
        "mcp",
        "council",
        "replay",
        "accept",
        "oracle",
        "delegate",
        "remote_run",
        "remote_batch",
        "start_process",
        "stop_process",
        "undo",
        "restore",
    ]
    data: dict = Field(default_factory=dict)
    # The page sent it by itself, such as a message that waited for the last one to end.
    automatic: bool = False


class Decision(Body):
    request_id: str = Field(max_length=40)
    decision: Literal["allow", "always", "deny", "partial"]
    hunks: list[int] | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=2000)


class Controls(Body):
    mode: Literal["plan", "build"] | None = None
    model: str | None = Field(default=None, max_length=200)
    permissions: Literal["ask", "auto-edit", "full-auto"] | None = None
    budget_tokens: int | None = Field(default=None, ge=1, le=100_000_000)
    budget_usd: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)
    max_iterations: int | None = Field(default=None, ge=1, le=MAX_STEPS)
    turn_timeout: float | None = Field(default=None, ge=1, le=86400, allow_inf_nan=False)


class ContextChange(Body):
    action: Literal["pin", "drop"]
    target: str = Field(min_length=1, max_length=1000)


class Branch(Body):
    checkpoint: int = Field(ge=1)


class Share(Body):
    include_tools: bool = False
    digest: str | None = Field(default=None, max_length=64)


class SetupCheck(Body):
    model: str | None = Field(default=None, max_length=200)
    probe: bool = False
    generate: bool = False
    runtime: bool = False


class PythonEnvironment(Body):
    enabled: bool


class CredentialMigration(Body):
    revision: str | None = Field(default=None, max_length=64)


class AcceptanceNotes(Body):
    revision: int = Field(strict=True, ge=0)
    items: list[dict] = Field(max_length=100)
    remaining: str = Field(max_length=20_000)


def create_app(
    root, *, token=None, origin="http://127.0.0.1:8765", service=None, project_manager=None
):
    token = token or secrets.token_urlsafe(32)
    cookie = secrets.token_urlsafe(32)
    cookie_name = "smok_session_" + hashlib.sha256(origin.encode()).hexdigest()[:12]
    host = origin.removeprefix("http://")
    if not host.startswith("127.0.0.1:") or not host.split(":")[-1].isdigit():
        raise ValueError("The GUI must use a loopback HTTP origin.")
    service = service or Service(root)

    @asynccontextmanager
    async def lifespan(_app):
        host = app.state.projects.native_host
        desktop = (
            asyncio.create_task(tell_desktop(service, host, choice_path(app))) if host else None
        )
        yield
        if desktop:
            desktop.cancel()
        # One failing resource must not leave the others (and their child processes) open.
        failure = None
        for close in (
            app.state.provider_authorization.close,
            service.git_steps.close,
            service.workbench_runtime.close,
            service.close,
            app.state.projects.close,
        ):
            try:
                await close()
            except Exception as exc:  # noqa: BLE001 - every resource gets its turn
                failure = failure or exc
        if failure is not None:
            raise failure

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service, app.state.token = service, token
    app.state.cookie_name = cookie_name

    from smok.gui.projects import attach_projects

    attach_projects(app, service.root, project_manager)

    from smok.gui.connections import attach_connections

    attach_connections(app, service)

    from smok.gui.model_catalog import attach_model_catalog

    attach_model_catalog(app, service)

    from smok.gui.workbench import attach_workbench

    attach_workbench(app, service, origin)

    from smok.gui.git_steps import attach_git_steps

    attach_git_steps(app, service)
    attach_attention(app)

    def authenticated(connection):
        value = connection.cookies.get(cookie_name, "")
        return bool(value and secrets.compare_digest(value, cookie))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if request.headers.get("host") != host:
            return JSONResponse({"detail": "Unrecognized host."}, status_code=403)
        request_origin = request.headers.get("origin")
        if (
            request_origin
            and request_origin != origin
            or request.method not in {"GET", "HEAD"}
            and request_origin != origin
        ):
            return JSONResponse({"detail": "Use this app's own browser origin."}, status_code=403)
        public = path in {"/api/login", "/api/health"} or (
            path.startswith("/api/shares/") and request.method == "GET"
        )
        if path.startswith("/api/") and not public and not authenticated(request):
            return JSONResponse(
                {"detail": "Open the launch link to connect to Smok."}, status_code=401
            )
        # Limit chunked bodies as well as Content-Length; never buffer an unbounded upload.
        if request.method not in {"GET", "HEAD"}:
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 9_000_000:
                    return JSONResponse({"detail": "Request exceeds 9 MB."}, status_code=413)
            request._body = bytes(raw)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "connect-src 'self' ws://"
                + host
                + "; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(ToolError)
    async def invalid(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(NativeConnectionError)
    async def native_unavailable(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _exc):
        # Validation errors can contain the input value, including an API key.
        return JSONResponse(
            {"detail": "Invalid request fields. Check the form values."}, status_code=422
        )

    @app.exception_handler(FileNotFoundError)
    async def missing(_request, _exc):
        return JSONResponse({"detail": "This session or file is unavailable."}, status_code=404)

    @app.get("/api/health")
    async def health():
        return {"ready": True}

    @app.post("/api/login")
    async def login(body: Login):
        if not secrets.compare_digest(body.token, token):
            raise HTTPException(401, "Invalid launch token.")
        response = JSONResponse({"connected": True})
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/bootstrap")
    async def bootstrap():
        catalog = await service.model_catalog.view()
        settings = service.config.view()
        selection = catalog.get("default_selection")
        if selection and selection["automatic"]:
            settings["default_model"] = selection["selector"]
        return {
            "mode": "workspace",
            # Its pages cannot send notifications; the app around them does.
            "desktop": app.state.projects.native_host is not None,
            "notifications": choice(choice_path(app)),
            "workspace": str(service.root),
            "settings": settings,
            "default_selection": selection,
            "sessions": await service.listing_async(),
        }

    @app.get("/api/sessions")
    async def sessions():
        return await service.listing_async()

    @app.get("/api/project/git")
    async def project_git():
        return await asyncio.to_thread(repository_status, service.root)

    @app.post("/api/project/git")
    async def initialize_project_git():
        async with service.operation_lock:
            service.require_idle()
            return await asyncio.to_thread(initialize_repository, service.root)

    @app.get("/api/project/python")
    async def project_python():
        from smok.python_runtime import status

        return await asyncio.to_thread(status, service.root)

    @app.post("/api/project/python")
    async def select_project_python(body: PythonEnvironment):
        return await service.update_python_environment(body.enabled)

    @app.get("/api/files")
    async def files(query: str = "", limit: int = 50):
        from smok.gui.lookup import workspace_files

        return await workspace_files(service.root, query, limit)

    @app.get("/api/sessions/search")
    async def search_sessions(query: str, limit: int = 30):
        return await service.search(query, limit)

    @app.get("/api/sessions/trash")
    async def trashed_sessions():
        return await service.listing_async(trashed=True)

    @app.post("/api/diagnostics")
    async def diagnostics(body: SetupCheck):
        from smok.diagnostics import diagnose

        if body.generate:
            from smok.gui.setup_check import generation_check

            async with service.operation_lock:
                service.require_idle()
                return await generation_check(service, body.model)
        return await diagnose(
            service.root,
            model=body.model or service.config.initial_model,
            config_path=service.config.config_path,
            base_url=service.config.base_url,
            probe=body.probe,
            choose=body.probe,
            runtime=body.runtime,
        )

    @app.post("/api/sessions")
    async def open_session(body: OpenSession):
        async with service.operation_lock:
            await service.model_catalog.view()
            model = body.model
            if not body.resume and not model and not service.config.has_explicit_default():
                selection = await service.model_catalog.default_selection()
                if not selection["selector"]:
                    raise ValueError(selection["reason"])
                model = selection["selector"]
            return service.open(resume=body.resume, model=model).view()

    @app.get("/api/sessions/{identifier}")
    async def session_view(identifier: str):
        return service.view(identifier)

    @app.get("/api/sessions/{identifier}/history")
    async def session_history(identifier: str, limit: int = 1200):
        return await service.history(identifier, limit)

    @app.delete("/api/sessions/{identifier}")
    async def release(identifier: str):
        async with service.operation_lock:
            session = service.owned(identifier)
            await session.close()
            del service.sessions[identifier]
        return {"closed": True}

    @app.post("/api/sessions/{identifier}/trash")
    async def trash_session(identifier: str):
        async with service.operation_lock:
            return await service.trash_session(identifier)

    @app.post("/api/sessions/{identifier}/restore")
    async def restore_session(identifier: str):
        async with service.operation_lock:
            return await asyncio.to_thread(service.restore_session, identifier)

    @app.post("/api/sessions/{identifier}/actions", status_code=202)
    async def action(identifier: str, body: Action):
        if body.action == "prompt":
            prompt = body.data.get("prompt")
            if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 100_000:
                raise ValueError("Enter a prompt of at most 100,000 characters.")
            if set(body.data) - {"prompt", "images", "required_checks"}:
                raise ValueError("Unknown prompt field.")
        elif len(json.dumps(body.data)) > 64_000:
            raise ValueError("Action input exceeds 64 KB.")
        if not body.automatic:
            service.person_is_here()
        async with service.operation_lock:
            session = service.owned(identifier)
            previous = (
                session.agent.model.config,
                session.team.primary,
                session.team.active_config,
            )
            try:
                if body.action in {"prompt", "compact"}:
                    await service.refresh_session_context(session)
                session.start(body.action, body.data)
            except BaseException:
                # Discovery can refresh global metadata, but a rejected action
                # must not change this chat's configuration or saved state.
                session.agent.model.config, session.team.primary, session.team.active_config = (
                    previous
                )
                raise
        return {"started": True}

    @app.post("/api/sessions/{identifier}/stop")
    async def stop(identifier: str):
        async with service.operation_lock:
            await service.owned(identifier).stop()
        return {"stopped": True}

    @app.get("/api/sessions/{identifier}/verification")
    async def verification(identifier: str):
        return await service.verification_async(identifier)

    @app.get("/api/sessions/{identifier}/checkpoints/{checkpoint}")
    async def restore_changes(identifier: str, checkpoint: int):
        return await asyncio.to_thread(service.restore_changes, identifier, checkpoint)

    @app.get("/api/sessions/{identifier}/acceptance")
    async def acceptance(identifier: str):
        # Validate session ownership/existence, including watch-only and branch sessions.
        view = service.view(identifier)
        return load_notes(Path(view["workspace"]), identifier)

    @app.put("/api/sessions/{identifier}/acceptance")
    async def acceptance_update(identifier: str, body: AcceptanceNotes):
        async with service.operation_lock:
            view = service.view(identifier)
            return await asyncio.to_thread(
                save_notes,
                Path(view["workspace"]),
                identifier,
                {"items": body.items, "remaining": body.remaining},
                body.revision,
            )

    @app.post("/api/sessions/{identifier}/approvals")
    async def approve(identifier: str, body: Decision):
        service.person_is_here()
        service.owned(identifier).decide(body.request_id, body.decision, body.hunks, body.reason)
        return {"decided": True}

    @app.get("/api/sessions/{identifier}/jobs/{job}")
    async def job_output(identifier: str, job: str, offset: int = 0):
        if offset < 0:
            raise ValueError("Offset must be nonnegative.")
        return json.loads(service.owned(identifier).agent.tools.jobs.poll(job, offset))

    @app.patch("/api/sessions/{identifier}")
    async def controls(identifier: str, body: Controls):
        async with service.operation_lock:
            session = service.owned(identifier)
            service.require_idle(session.root)
            agent = session.agent
            if body.model:
                await service.model_catalog.view()
                config = service.config.resolve(body.model)
                agent.model = service.factory(config)
                session.team.primary = session.team.active_config = config
            if body.mode:
                agent.set_mode(body.mode)
            if body.permissions:
                agent.policy.mode = body.permissions
            if "budget_tokens" in body.model_fields_set or "budget_usd" in body.model_fields_set:
                # Keep consumed usage and pending reservations; changing limits never resets spend.
                budget = agent.budget
                if "budget_tokens" in body.model_fields_set:
                    budget.tokens = body.budget_tokens
                if "budget_usd" in body.model_fields_set:
                    budget.dollars = body.budget_usd
            if body.max_iterations:
                agent.max_iterations = body.max_iterations
            if "turn_timeout" in body.model_fields_set:
                agent.turn_timeout = body.turn_timeout
            agent.save()
            return session.view()

    @app.post("/api/sessions/{identifier}/context")
    async def context(identifier: str, body: ContextChange):
        async with service.operation_lock:
            session = service.owned(identifier)
            service.require_idle(session.root)
            if body.action == "pin":
                session.agent.context.pin(body.target)
            else:
                session.agent.context.drop(body.target, session.agent.messages)
            session.agent.save()
            return session.view()

    @app.post("/api/sessions/{identifier}/branch")
    async def branch(identifier: str, body: Branch):
        async with service.operation_lock:
            return (await service.branch(identifier, body.checkpoint)).view()

    @app.get("/api/settings")
    async def settings():
        return service.config.view()

    @app.get("/api/settings/model")
    async def model_settings(name: str):
        return service.config.model_settings(name)

    @app.put("/api/settings")
    async def update_settings(body: dict):
        if len(json.dumps(body)) > 128_000:
            raise ValueError("Settings exceed 128 KB.")
        try:
            return await service.update_settings(body)
        except OSError as exc:
            raise HTTPException(
                409, "Settings could not be saved. Reopen Settings and retry."
            ) from exc

    @app.post("/api/settings/credentials/migrate")
    async def migrate_credentials(body: CredentialMigration):
        try:
            return await service.migrate_credentials(body.revision)
        except OSError as exc:
            raise HTTPException(
                409, "Credential migration could not finish. Reopen Settings and retry."
            ) from exc

    def projection(identifier, include_tools):
        result = share_projection(service.view(identifier), include_tools=include_tools)
        # Redact configured key values too; the human preview still covers arbitrary secrets.
        secret_names = {item["name"] for item in service.config.view()["secrets"]}
        values = {os.getenv(name) for name in secret_names} - {None, ""}

        def redact(text):
            for secret in sorted(values, key=len, reverse=True):
                text = text.replace(secret, "[REDACTED]")
            return text

        result["title"] = redact(result["title"])
        for message in result["messages"]:
            for block in message["content"]:
                for key in ("text", "content", "arguments", "name"):
                    if key in block:
                        block[key] = redact(block[key])
        serialized = json.dumps(result, ensure_ascii=False)
        return result, hashlib.sha256(serialized.encode()).hexdigest()

    @app.post("/api/sessions/{identifier}/share-preview")
    async def preview_share(identifier: str, body: Share):
        snapshot, digest = projection(identifier, body.include_tools)
        return {"snapshot": snapshot, "digest": digest}

    @app.post("/api/sessions/{identifier}/shares")
    async def create_share(identifier: str, body: Share):
        snapshot, digest = projection(identifier, body.include_tools)
        if body.digest != digest:
            raise ValueError("The transcript changed. Preview it again before sharing.")
        key = secrets.token_urlsafe(24)
        snapshot.update(expires=time.time() + 7 * 86400)
        write_json(state_path(service.root, "shares", key + ".json"), snapshot)
        return {"id": key, "url": origin + "/share/" + key, "expires": snapshot["expires"]}

    def share_path(key):
        if len(key) != 32 or not all(c.isalnum() or c in "_-" for c in key):
            raise HTTPException(404, "Share unavailable.")
        return state_path(service.root, "shares", key + ".json")

    @app.get("/api/shares/{key}")
    async def read_share(key: str):
        data = json.loads(share_path(key).read_text())
        if data["expires"] < time.time():
            raise HTTPException(410, "This share has expired.")
        return data

    @app.delete("/api/shares/{key}")
    async def revoke_share(key: str):
        share_path(key).unlink(missing_ok=True)
        return {"revoked": True}

    @app.get("/api/shares")
    async def list_shares():
        directory = state_path(service.root, "shares")
        rows = []
        if directory.exists():
            for path in sorted(directory.glob("*.json")):
                # A stray or damaged file must not hide every valid share.
                try:
                    value = json.loads(share_path(path.stem).read_text())
                    title, expires = value["title"], value["expires"]
                    if not isinstance(title, str) or type(expires) not in {int, float}:
                        continue
                except (HTTPException, OSError, ValueError, KeyError, TypeError):
                    continue
                if expires < time.time():
                    # An expired snapshot can no longer be opened; do not keep its transcript.
                    path.unlink(missing_ok=True)
                    continue
                rows.append(
                    {
                        "id": path.stem,
                        "title": title,
                        "expires": expires,
                        "url": origin + "/share/" + path.stem,
                    }
                )
                if len(rows) == 100:
                    break
        return rows

    @app.websocket("/api/sessions/{identifier}/events")
    async def events(socket: WebSocket, identifier: str):
        if (
            socket.headers.get("host") != host
            or socket.headers.get("origin") != origin
            or not authenticated(socket)
        ):
            await socket.close(code=1008)
            return
        await socket.accept()
        queue = asyncio.Queue(maxsize=256)
        owned = service.sessions.get(identifier)
        if owned:
            owned.listeners.add(queue)
        last_metadata = 0
        told = {}

        async def send_snapshot(view):
            nonlocal told
            told = for_page(service)
            await socket.send_json({"type": "snapshot", "data": {**view, **told}})

        try:
            view = service.view(identifier)
            await send_snapshot(view)
            previous = view.get("journal_revision", view.get("record_count"))
            while True:
                # In any task, not only this one: a hidden page does not read the list.
                if (news := for_page(service)) != told:
                    told = news
                    await socket.send_json({"type": "waiting", "data": news})
                if owned is None and identifier in service.sessions:
                    owned = service.sessions[identifier]
                    owned.listeners.add(queue)
                    await send_snapshot(owned.view())
                    last_metadata = time.monotonic()
                    continue
                if owned and owned is not service.sessions.get(identifier):
                    await socket.close(code=1012)
                    break
                if owned:
                    packet = {"type": "nothing"}
                    try:
                        packet = await asyncio.wait_for(queue.get(), 2)
                        if packet["type"] == "resync":
                            await send_snapshot(owned.view())
                        else:
                            await socket.send_json(packet)
                    except TimeoutError:
                        pass
                    # After the last event of an action nothing more may come for a while,
                    # so what it changed, such as the checkpoints, is sent right away.
                    ended = packet["type"] == "idle"
                    if ended or time.monotonic() - last_metadata > 0.3:
                        data = owned.view(metadata=True)
                        await socket.send_json({"type": "metadata", "data": data})
                        last_metadata = time.monotonic()
                else:
                    await asyncio.sleep(1)
                    if identifier in service.sessions:
                        continue  # resumed while waiting; the owned branch takes over
                    # Resolve the folder here; the disk read must not touch live state.
                    view = await asyncio.to_thread(
                        service.unowned_view, service.root_for(identifier), identifier
                    )
                    revision = view.get("journal_revision", view.get("record_count"))
                    if revision != previous:
                        previous = revision
                        await send_snapshot(view)
                    else:
                        await socket.send_json({"type": "heartbeat", "data": {}})
        except (WebSocketDisconnect, OSError, RuntimeError):
            pass
        except (ValueError, FileNotFoundError):
            await socket.close(code=1008)
        finally:
            if owned:
                owned.listeners.discard(queue)

    assets = Path(__file__).parent / "static"

    @app.get("/{path:path}")
    async def frontend(path: str):
        target = (assets / path).resolve()
        if not target.is_relative_to(assets.resolve()) or Path(path).name.startswith("."):
            raise HTTPException(404)
        if path.startswith("api/"):
            raise HTTPException(404)
        if target.is_file():
            return FileResponse(target)
        index = assets / "index.html"
        if not index.exists():
            return JSONResponse(
                {"detail": "Build the GUI with npm --prefix web run build."}, status_code=503
            )
        return FileResponse(index)

    return app
