"""Project hub, private cross-project registry, and isolated workspace launchers."""

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from smok.secrets import launch_environment
from smok.state import write_json


def data_directory():
    if os.environ.get("SMOK_PROJECTS_DATA"):
        return Path(os.environ["SMOK_PROJECTS_DATA"]).expanduser().resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Smok"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Smok"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "smok"


def folder(value):
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError("Choose an existing project folder.")
    return path


class ProjectRegistry:
    def __init__(self, path=None):
        self.path = Path(path) if path else data_directory() / "projects.json"

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = self.path.with_suffix(".lock")
        if self.path.is_symlink() or lock.is_symlink():
            raise ValueError("Project registry files cannot be symbolic links.")
        with lock.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
            else:
                import fcntl

            deadline = time.monotonic() + 3
            while True:
                try:
                    if os.name == "nt":
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise ValueError(
                            "The project registry is busy. Try again shortly."
                        ) from exc
                    time.sleep(0.05)
            try:
                yield
            finally:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def _read(self):
        if not self.path.exists():
            return []
        if self.path.stat().st_size > 1_000_000:
            raise ValueError("The project registry is too large to read safely.")
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data, dict) or type(data.get("version")) is not int:
                raise ValueError
            if data["version"] != 1:
                raise ValueError
            rows = data["projects"]
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError
            limits = {
                "path": 4096,
                "name": 255,
                "last_opened": 64,
                "goal": 4000,
                "audience": 2000,
                "kind": 100,
                "stack": 200,
            }
            clean = []
            for row in rows:
                if not isinstance(row, dict) or "path" not in row:
                    raise ValueError
                for key, limit in limits.items():
                    if key in row and (
                        not isinstance(row[key], str) or len(row[key]) > limit or "\0" in row[key]
                    ):
                        raise ValueError
                if not row["path"] or not Path(row["path"]).is_absolute():
                    raise ValueError
                if "last_opened" in row:
                    datetime.fromisoformat(row["last_opened"])
                clean.append({key: row[key] for key in limits if key in row})
            return clean
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(
                "The project registry is unreadable. Its file has been preserved."
            ) from exc

    def listing(self):
        with self.locked():
            return [{**row, "exists": Path(row["path"]).is_dir()} for row in self._read()]

    def remember(self, path, **metadata):
        path = folder(path)
        with self.locked():
            rows = self._read()
            previous = next((row for row in rows if row["path"] == str(path)), {})
            row = {
                **previous,
                **metadata,
                "path": str(path),
                "name": path.name or str(path),
                "last_opened": datetime.now(UTC).isoformat(),
            }
            write_json(
                self.path,
                {
                    "version": 1,
                    "projects": [row, *[r for r in rows if r["path"] != str(path)]][:100],
                },
            )
            return {**row, "exists": True}

    def forget(self, path):
        target = str(Path(path).expanduser().resolve())
        with self.locked():
            write_json(
                self.path,
                {"version": 1, "projects": [row for row in self._read() if row["path"] != target]},
            )

    def create(self, *, name, parent, goal="", audience="", kind="", stack=""):
        name = name.strip()
        if (
            not name
            or len(name) > 80
            or name.startswith(".")
            or name.endswith((".", " "))
            or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            or name.upper().split(".")[0]
            in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *[f"COM{i}" for i in range(1, 10)],
                *[f"LPT{i}" for i in range(1, 10)],
            }
        ):
            raise ValueError(
                "Use a project name of 1–80 characters without path separators or reserved names."
            )
        root = folder(parent) / name
        try:
            root.mkdir(mode=0o755)
        except FileExistsError as exc:
            raise ValueError(
                "That folder already exists. Open it or choose another project name."
            ) from exc
        brief = [
            f"# {name}",
            "",
            "## Goal",
            "",
            goal.strip() or "Describe what this project should accomplish.",
        ]
        if audience.strip():
            brief += ["", "## Who it is for", "", audience.strip()]
        if kind.strip() or stack.strip():
            brief += ["", "## Starting choices", ""]
            if kind.strip():
                brief.append(f"- Project type: {kind.strip()}")
            if stack.strip():
                brief.append(f"- Preferred stack: {stack.strip()}")
        brief += [
            "",
            "## First steps",
            "",
            "- Review this brief and clarify the first useful outcome.",
            "- Choose the smallest implementation that supports that outcome.",
            "- Add a way to run and verify the project.",
            "",
        ]
        try:
            with (root / "PROJECT.md").open("x", encoding="utf-8") as stream:
                stream.write("\n".join(brief))
        except OSError:
            with contextlib.suppress(OSError):
                root.rmdir()  # Never remove files another process added.
            raise
        metadata = dict(
            goal=goal.strip(), audience=audience.strip(), kind=kind.strip(), stack=stack.strip()
        )
        try:
            return self.remember(root, **metadata)
        except (OSError, ValueError):
            return {
                "path": str(root),
                "name": name,
                "exists": True,
                **metadata,
                "warning": "Project created, but recent projects could not be saved.",
            }


def steady_port(root):
    """The same port for a project each time, if it is free.

    A browser remembers what it was allowed, such as notifications, for an address with
    its port. Below the range that systems hand out by themselves.
    """
    return 20_000 + int(hashlib.sha256(str(root).encode()).hexdigest()[:8], 16) % 10_000


class NativeHost:
    """Per-sidecar request/reply bridge; only authenticated routes send host actions."""

    def __init__(self):
        self.pending = {}
        self.loop = None

    def _deliver(self, value):
        pending = self.pending.get(value.get("id"))
        if pending and not pending.done():
            if value.get("error"):
                pending.set_exception(ValueError(str(value["error"])[:500]))
            else:
                pending.set_result(value.get("result", {}))

    def _listen(self):
        for line in sys.stdin:
            if len(line) > 16_384:
                continue
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    self.loop.call_soon_threadsafe(self._deliver, value)
            except (ValueError, RuntimeError):
                continue

    def tell(self, action, **data):
        """News that needs no reply."""
        print(json.dumps({"event": action, "id": uuid4().hex, **data}), flush=True)

    async def request(self, action, **data):
        if self.loop is None:
            self.loop = asyncio.get_running_loop()
            threading.Thread(target=self._listen, daemon=True).start()
        identifier = uuid4().hex
        pending = self.loop.create_future()
        self.pending[identifier] = pending
        try:
            print(json.dumps({"event": action, "id": identifier, **data}), flush=True)
            return await asyncio.wait_for(pending, 180 if action == "choose_directory" else 45)
        except TimeoutError as exc:
            raise ValueError(
                "The desktop host did not finish opening the project. Try again."
            ) from exc
        finally:
            self.pending.pop(identifier, None)


class ProjectManager:
    def __init__(
        self,
        current=None,
        *,
        registry=None,
        native_host=None,
        model=None,
        config=None,
        base_url=None,
        coordinator=None,
    ):
        self.current = folder(current) if current else None
        self.registry = registry or ProjectRegistry()
        self.native_host = native_host
        # Browser workspaces hand off switches to the original launcher, which
        # owns all workspace processes. This capability is never stored in the
        # recent-project registry or exposed in a workspace response.
        self.coordinator = self._launch_url(coordinator) if coordinator else None
        self.options = {
            "--model": model,
            "--config": str(Path(config).resolve()) if config else None,
            "--base-url": base_url,
        }
        self.children = {}
        self.lock = asyncio.Lock()
        self.closing = False
        self.close_task = None
        self.url = None

    @staticmethod
    def _launch_url(value):
        if not isinstance(value, str):
            raise ValueError("Invalid project server handshake.")
        parsed = urlparse(value)
        try:
            valid_port = parsed.port is not None and 0 < parsed.port < 65536
        except ValueError:
            valid_port = False
        if (
            parsed.scheme != "http"
            or not re.fullmatch(r"127\.0\.0\.1:\d+", parsed.netloc)
            or not valid_port
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or not re.fullmatch(r"token=[A-Za-z0-9_-]{1,256}", parsed.fragment)
        ):
            raise ValueError("Invalid project server handshake.")
        return parsed

    async def _forward_open(self, root):
        origin = f"{self.coordinator.scheme}://{self.coordinator.netloc}"
        try:
            async with httpx.AsyncClient(
                base_url=origin,
                headers={"origin": origin},
                timeout=httpx.Timeout(45, connect=5),
                trust_env=False,
            ) as client:
                login = await client.post(
                    "/api/login",
                    json={"token": self.coordinator.fragment.removeprefix("token=")},
                )
                login.raise_for_status()
                response = await client.post("/api/projects/open", json={"path": str(root)})
                if response.status_code == 409:
                    detail = response.json().get("detail")
                    if isinstance(detail, str):
                        raise ValueError(detail[:500])
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict) or result.get("opened") != "current":
                    raise ValueError("The project switcher returned an invalid response.")
                self._launch_url(result.get("url", ""))
                return result
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            # Do not fall back to a new child: it would duplicate an existing
            # project's live sessions and split ownership across launchers.
            raise ValueError(
                "The project switcher is unavailable. Restart Smok and try again."
            ) from exc

    async def view(self):
        parent = Path.home() / "Documents" / "Projects"
        if not parent.is_dir():
            parent = Path.home() / "Documents"
        if not parent.is_dir():
            parent = Path.home()
        warning = None
        try:
            recent = await asyncio.to_thread(self.registry.listing)
        except (OSError, ValueError):
            recent = []
            warning = "Recent projects could not be read. Your registry file has been preserved."
        return {
            "mode": "workspace" if self.current else "projects",
            "host": "desktop" if self.native_host else "browser",
            "current": {"path": str(self.current), "name": self.current.name}
            if self.current
            else None,
            "recent": recent,
            "warning": warning,
            "default_parent": str(parent),
            "can_choose_directory": self.native_host is not None,
        }

    async def open(self, value):
        if self.closing:
            raise ValueError("Smok is shutting down. Open the project again after restarting.")
        root = await asyncio.to_thread(folder, value)
        async with self.lock:
            if self.closing:
                raise ValueError("Smok is shutting down. Open the project again after restarting.")
            if self.native_host:
                await self.native_host.request("open_project", workspace=str(root))
                target = {"opened": "current"}
            elif self.coordinator:
                return await self._forward_open(root)
            else:
                if root == self.current and self.url:
                    url = self.url
                elif root in self.children and self.children[root][0].returncode is None:
                    url = self.children[root][1]
                else:
                    command = (
                        [sys.executable]
                        if getattr(sys, "frozen", False)
                        else [sys.executable, "-m", "smok.gui.launcher"]
                    )
                    command += [
                        "--workspace",
                        str(root),
                        "--port",
                        str(steady_port(root)),
                        "--any-port",
                        "--no-browser",
                        "--handshake-only",
                        "--parent-pid",
                        str(os.getpid()),
                    ]
                    for key, option in self.options.items():
                        if option is not None:
                            command += [key, str(option)]
                    child = await asyncio.create_subprocess_exec(
                        *command,
                        # Another project's saved keys must not reach this child.
                        env={
                            **launch_environment(),
                            **({"SMOK_PROJECT_COORDINATOR": self.url} if self.url else {}),
                        },
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE,
                        limit=16_384,
                    )
                    try:
                        line = await asyncio.wait_for(child.stdout.readline(), 30)
                        url = json.loads(line)["url"]
                        self._launch_url(url)
                    except BaseException:
                        await self._stop(child)
                        raise
                    self.children[root] = (child, url)
                target = {"opened": "current", "url": url}
            try:
                project = await asyncio.to_thread(self.registry.remember, root)
            except (OSError, ValueError):
                project = {
                    "path": str(root),
                    "name": root.name,
                    "exists": True,
                    "warning": "Project opened, but recent projects could not be saved.",
                }
            return {"project": project, "warning": project.get("warning"), **target}

    async def _stop(self, child):
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.terminate()
            try:
                await asyncio.wait_for(child.wait(), 25)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    child.kill()
                await child.wait()

    async def close(self):
        if self.close_task is None:
            self.closing = True

            async def cleanup():
                # An in-flight launch may not have registered its child yet.
                # Drain only once it has released the same lock used by open().
                async with self.lock:
                    children, self.children = self.children, {}
                await asyncio.gather(*(self._stop(child) for child, _ in children.values()))

            self.close_task = asyncio.create_task(cleanup())
        # Lifespan and launcher cleanup share one task, even if a waiter cancels.
        await asyncio.shield(self.close_task)


class ProjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpenProject(ProjectBody):
    path: str = Field(min_length=1, max_length=4096)


class CreateProject(ProjectBody):
    name: str = Field(min_length=1, max_length=80)
    parent: str = Field(min_length=1, max_length=4096)
    goal: str = Field(default="", max_length=4000)
    audience: str = Field(default="", max_length=2000)
    kind: str = Field(default="", max_length=100)
    stack: str = Field(default="", max_length=200)


class ChooseFolder(ProjectBody):
    purpose: str = Field(pattern="^(open|parent)$")


def attach_projects(app, current=None, manager=None):
    manager = manager or ProjectManager(current)
    app.state.projects = manager

    async def access(operation):
        try:
            return await operation
        except OSError as exc:
            raise ValueError(
                "Could not access the project folder or registry. "
                "Check that the location exists and you have permission to use it."
            ) from exc

    @app.get("/api/projects")
    async def projects():
        return await manager.view()

    @app.post("/api/projects/open")
    async def open_project(body: OpenProject):
        return await access(manager.open(body.path))

    @app.post("/api/projects/create")
    async def create_project(body: CreateProject):
        project = await access(asyncio.to_thread(manager.registry.create, **body.model_dump()))
        try:
            return await manager.open(project["path"])
        except (ValueError, OSError, TimeoutError):
            return {
                "project": project,
                "warning": project.get("warning"),
                "opened": "none",
                "error": "Project created, but it could not be opened. Use Open project to retry.",
            }

    @app.post("/api/projects/forget")
    async def forget_project(body: OpenProject):
        await access(asyncio.to_thread(manager.registry.forget, body.path))
        return await manager.view()

    @app.post("/api/projects/choose-folder")
    async def choose_folder(body: ChooseFolder):
        if manager.native_host is None:
            raise ValueError(
                "Enter the folder path in the browser. "
                "The desktop app also offers a folder chooser."
            )
        return await access(manager.native_host.request("choose_directory", purpose=body.purpose))

    return manager


def create_hub_app(*, token, origin, manager):
    """The welcome screen has no project Service or filesystem tools."""
    host = origin.removeprefix("http://")
    if not re.fullmatch(r"127\.0\.0\.1:\d+", host):
        raise ValueError("The project hub must use a loopback HTTP origin.")
    cookie = secrets.token_urlsafe(32)
    cookie_name = "smok_session_" + hashlib.sha256(origin.encode()).hexdigest()[:12]

    @asynccontextmanager
    async def lifespan(_app):
        yield
        await manager.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.token = token
    app.state.cookie_name = cookie_name
    attach_projects(app, manager=manager)

    @app.middleware("http")
    async def guard(request: Request, call_next):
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
        if request.url.path.startswith("/api/") and request.url.path not in {
            "/api/login",
            "/api/health",
        }:
            if not secrets.compare_digest(request.cookies.get(cookie_name, ""), cookie):
                return JSONResponse(
                    {"detail": "Open the launch link to connect to Smok."}, status_code=401
                )
        if request.method not in {"GET", "HEAD"}:
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 100_000:
                    return JSONResponse({"detail": "Request exceeds 100 KB."}, status_code=413)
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
                "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'",
            }
        )
        return response

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    async def invalid(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def validation(_request, _exc):
        return JSONResponse(
            {"detail": "Invalid project fields. Check the form values."}, status_code=422
        )

    @app.get("/api/health")
    async def health():
        return {"ready": True}

    @app.post("/api/login")
    async def login(request: Request):
        value = await request.json()
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("token"), str)
            or not secrets.compare_digest(value["token"], token)
        ):
            raise HTTPException(401, "Invalid launch token.")
        response = JSONResponse({"connected": True})
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/bootstrap")
    async def bootstrap():
        return {"mode": "projects", "workspace": None, "projects": await manager.view()}

    assets = Path(__file__).parent / "static"

    @app.get("/{path:path}")
    async def frontend(path: str):
        target = (assets / path).resolve()
        if (
            not target.is_relative_to(assets.resolve())
            or Path(path).name.startswith(".")
            or path.startswith("api/")
        ):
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
