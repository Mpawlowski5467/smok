"""Bounded native-agent tasks, separate from Smok model sessions and journals."""

import asyncio
import contextlib
import copy
import json
import re
import shutil
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from . import native
from .authentication import LOGIN_ACTIVE, NativeLogin
from .errors import NativeConnectionError
from .transport import Lines

ACTIVE = {"starting", "running", "awaiting_approval"}
MAX_OUTPUT = 256_000
MAX_EVENTS = 512
PROVIDERS = {"codex": ("Codex", "codex"), "claude-code": ("Claude Code", "claude")}


def now():
    return datetime.now(UTC).isoformat()


def bounded(value, depth=0):
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        if len(value) <= 8000:
            return value
        # A person may approve what this shows, so it must not look complete.
        return value[:7900] + f"\n[Cut here: {len(value) - 7900:,} more characters are not shown]"
    if isinstance(value, list):
        return [bounded(item, depth + 1) for item in value[:40]]
    if isinstance(value, dict):
        return {
            str(k)[:100]: (
                "[redacted]"
                if re.search(r"token|password|secret|authorization|api.?key", str(k), re.I)
                else bounded(v, depth + 1)
            )
            for k, v in list(value.items())[:40]
        }
    return value if value is None or isinstance(value, (bool, int, float)) else str(value)[:100]


@dataclass
class Run:
    provider: str
    model: str | None
    permission: str
    id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "starting"
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    output: str = ""
    error: str | None = None
    cursor: int = 0
    truncated: bool = False
    history: deque = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    approvals: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    answering: set = field(default_factory=set)
    items: dict = field(default_factory=dict)
    task: asyncio.Task | None = None
    rpc: object = None
    thread: str | None = None
    turn: str | None = None

    def event(self, kind, data):
        self.cursor += 1
        self.updated_at = now()
        self.truncated |= len(self.history) == self.history.maxlen
        value = bounded(data)
        if len(json.dumps(value)) > 24_000:
            value = {"message": "Native event exceeded the display limit.", "truncated": True}
            self.truncated = True
        self.history.append({"id": self.cursor, "type": kind, "data": value})

    def text(self, value):
        if not isinstance(value, str):
            return
        remaining = MAX_OUTPUT - len(self.output)
        self.output += value[:remaining]
        self.truncated |= len(value) > remaining
        self.event("text_delta", {"text": value[:remaining]})

    def state(self, state):
        self.status = state
        self.event("state", {"status": state})

    def snapshot(self):
        return copy.deepcopy(
            {
                "id": self.id,
                "provider": self.provider,
                "model": self.model,
                "permission": self.permission,
                "status": self.status,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "output": self.output,
                "error": self.error,
                "approvals": list(self.approvals.values()),
                "cursor": self.cursor,
                "truncated": self.truncated,
                "cost_usd": None,
                "cost_status": "unknown",
            }
        )


class ExternalConnections:
    def __init__(self, root: Path, *, executables=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("External tasks require an existing project directory.")
        self.executables = executables or {}
        self.runs = {}
        self.lock = asyncio.Lock()
        self.logins = {}
        self.closed = False

    @property
    def busy(self):
        return any(
            run.status in ACTIVE or (run.task and not run.task.done()) for run in self.runs.values()
        )

    @property
    def login_busy(self):
        return any(
            login.status in LOGIN_ACTIVE or (login.task and not login.task.done())
            for login in self.logins.values()
        )

    @property
    def login_rpc(self):
        return next((login.rpc for login in self.logins.values() if login.rpc), None)

    @property
    def login_task(self):
        return next(
            (login.task for login in self.logins.values() if login.task and not login.task.done()),
            None,
        )

    def _program(self, provider):
        if provider not in PROVIDERS:
            raise ValueError("Unknown native connection.")
        if provider in self.executables:
            return list(self.executables[provider])
        path = shutil.which(PROVIDERS[provider][1])
        if not path:
            raise NativeConnectionError(f"Install the official {PROVIDERS[provider][0]} CLI first.")
        return [str(Path(path).absolute())]

    def _run(self, identifier):
        if identifier not in self.runs:
            raise ValueError("Unknown external run.")
        return self.runs[identifier]

    def snapshot(self, identifier):
        return self._run(identifier).snapshot()

    def events(self, identifier, after=0):
        run = self._run(identifier)
        if type(after) is not int or after < 0 or after > run.cursor:
            raise ValueError("Invalid external event cursor.")
        oldest = run.history[0]["id"] if run.history else 1
        return {
            "events": copy.deepcopy([row for row in run.history if row["id"] > after]),
            "cursor": run.cursor,
            "truncated": after < oldest - 1,
            "run": run.snapshot(),
        }

    async def _account(self, provider, program, allow_api_billing=False):
        if provider == "claude-code":
            return await native.claude_account(
                program, self.root, allow_api_billing=allow_api_billing
            )
        rpc = await native.codex_open(program, self.root, allow_api_billing=allow_api_billing)
        try:
            return await native.codex_account(rpc)
        finally:
            await rpc.close()

    async def status(self):
        async def one(provider):
            title, binary = PROVIDERS[provider]
            row = {
                "id": provider,
                "title": title,
                "installed": False,
                "version": None,
                "authenticated": False,
                "auth_kind": "none",
                "ready": False,
                "login": {
                    "kind": "browser",
                    "command": f"{binary} login" if provider == "codex" else "claude auth login",
                },
                "error": None,
                "cost_usd": None,
                "cost_status": "unknown",
            }
            try:
                program = self._program(provider)
                row["installed"] = True
                row["version"] = await native.inspect(
                    program, self.root, claude=provider == "claude-code"
                )
                row.update(await self._account(provider, program))
                row["ready"] = row["authenticated"] and row["auth_kind"] == "subscription"
                if row["auth_kind"] == "api":
                    row["error"] = "Native API billing requires explicit confirmation before a run."
            except NativeConnectionError as exc:
                row["error"] = str(exc)[:300]
            except Exception:
                row["error"] = (
                    "Could not inspect the native CLI. Check its installation and sign-in."
                )
            if not row["ready"]:
                # A live check contradicts any preflight remembered for model requests.
                native.forget_preflight(provider)
            return row

        return {
            "connections": await asyncio.gather(*(one(p) for p in PROVIDERS)),
            "logins": [login.snapshot() for login in self.logins.values()],
        }

    async def models(self, provider):
        program = self._program(provider)
        if provider == "claude-code":
            return native.claude_models()
        rpc = await native.codex_open(program, self.root)
        try:
            return await self._codex_models(program, rpc)
        finally:
            await rpc.close()

    async def _codex_models(self, program, rpc):
        # The picker and both execution modes must validate the same catalog.
        result = await native.codex_models(rpc)
        if result["source"] == "custom-native":
            return await native.codex_bundled_models(program, self.root)
        # Some CLI versions omit capacity from model/list. Enrich exact official
        # identifiers only, without replacing the account's selectable catalog.
        if any(
            not row.get("context_limits", {}).get("model_max_tokens") for row in result["models"]
        ):
            try:
                bundled = await native.codex_bundled_models(program, self.root)
                metadata = {row["id"]: row.get("context_limits", {}) for row in bundled["models"]}
                for row in result["models"]:
                    row["context_limits"] = {
                        **metadata.get(row["id"], {}),
                        **{k: v for k, v in row.get("context_limits", {}).items() if v is not None},
                    }
            except NativeConnectionError:
                pass  # Unknown capacity stays unknown when the installed CLI cannot report it.
        return result

    def login_status(self, identifier):
        if identifier not in self.logins:
            raise ValueError("Unknown sign-in attempt.")
        return self.logins[identifier].snapshot()

    def login_snapshots(self):
        return [login.snapshot() for login in self.logins.values()]

    async def cancel_login(self, identifier):
        async with self.lock:
            if identifier not in self.logins:
                raise ValueError("Unknown sign-in attempt.")
            return await self.logins[identifier].cancel()

    async def login(self, provider):
        program = self._program(provider)
        async with self.lock:
            if self.closed or self.busy:
                raise NativeConnectionError(
                    "Finish the active task before changing native authentication."
                )
            for attempt in self.logins.values():
                if attempt.status in LOGIN_ACTIVE or (attempt.task and not attempt.task.done()):
                    if attempt.provider == provider and attempt.status in LOGIN_ACTIVE:
                        return {**attempt.snapshot(), "reused": True}
                    raise NativeConnectionError(
                        "Finish or cancel the current sign-in before starting another."
                    )
            while len(self.logins) >= 20:
                self.logins.pop(next(iter(self.logins)))
            attempt = NativeLogin(provider)
            self.logins[attempt.id] = attempt
            await attempt.start(program, self.root)
            return {**attempt.snapshot(), "reused": False}

    async def start(
        self,
        provider,
        prompt,
        *,
        model=None,
        permission="read-only",
        seconds=300,
        allow_api_billing=False,
    ):
        program = self._program(provider)
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 64_000:
            raise ValueError("A native task needs a prompt of at most 64 KB.")
        if provider == "codex" and not model:
            raise ValueError("Choose a Codex model from the native model list before starting.")
        if model is not None and (
            not isinstance(model, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}", model)
        ):
            raise ValueError("Invalid native model ID.")
        if permission not in {"read-only", "workspace-write"}:
            raise ValueError("Choose read-only or workspace-write permissions.")
        if type(seconds) not in {int, float} or not 1 <= seconds <= 900:
            raise ValueError("Native task timeout must be between 1 and 900 seconds.")
        if type(allow_api_billing) is not bool:
            raise ValueError("API billing confirmation must be a boolean.")
        async with self.lock:
            if self.closed or self.busy or self.login_busy:
                raise NativeConnectionError(
                    "Another native task or sign-in is active, or this connection is closed."
                )
            while len(self.runs) >= 20:
                self.runs.pop(next(iter(self.runs)))
            run = Run(provider, model, permission)
            self.runs[run.id] = run
            run.event("state", {"status": "starting"})
            run.task = asyncio.create_task(
                self._drive(run, program, prompt, seconds, allow_api_billing)
            )
            return run.snapshot()

    async def _drive(self, run, program, prompt, seconds, allow_api_billing):
        try:
            async with asyncio.timeout(seconds):
                await native.inspect(program, self.root, claude=run.provider == "claude-code")
                account = await self._account(run.provider, program, allow_api_billing)
                if not account["authenticated"]:
                    raise NativeConnectionError(
                        "Sign in directly with the official native CLI before running a task."
                    )
                if account["auth_kind"] != "subscription" and not allow_api_billing:
                    raise NativeConnectionError(
                        "Native API billing requires explicit confirmation; no task was sent."
                    )
                run.state("running")
                if run.provider == "codex":
                    if run.permission == "read-only":
                        await self._codex_readonly(run, program, prompt, allow_api_billing)
                    else:
                        await self._codex(run, program, prompt, allow_api_billing)
                else:
                    await self._claude(run, program, prompt, allow_api_billing)
        except TimeoutError:
            run.error = "Native task reached its time limit."
            run.state("timed_out")
        except asyncio.CancelledError:
            run.state("cancelled")
        except NativeConnectionError as exc:
            run.error = str(exc)[:500]
            run.state("failed")
        except Exception:
            run.error = "The native task could not continue. Check the official CLI installation."
            run.state("failed")
        finally:
            run.pending.clear()
            run.approvals.clear()
            run.items.clear()
            if run.rpc:
                await run.rpc.close()
                run.rpc = None

    async def _codex_readonly(self, run, program, prompt, allow_api_billing):
        await native.require_codex_readonly_exec(program, self.root)
        rpc = await native.codex_open(program, self.root, allow_api_billing=allow_api_billing)
        run.rpc = rpc
        try:
            account = await native.codex_account(rpc)
            if not account["authenticated"] or (
                account["auth_kind"] != "subscription" and not allow_api_billing
            ):
                raise NativeConnectionError("Native authentication changed; no task was sent.")
            disabled = await native.codex_disabled_mcp(rpc, self.root, complete_transports=True)
            await rpc.close()
            run.rpc = None
            rpc = await native.codex_open(
                program, self.root, allow_api_billing=allow_api_billing, extra=disabled
            )
            run.rpc = rpc
            await native.codex_disabled_mcp(rpc, self.root, require_disabled=True)
            catalog = await self._codex_models(program, rpc)
            if run.model not in {row["id"] for row in catalog["models"]}:
                raise NativeConnectionError(
                    "Choose a Codex model from the native model list before starting."
                )
        finally:
            await rpc.close()
            run.rpc = None
        lines = await Lines.open(
            native.codex_readonly_command(program, run.model, disabled),
            self.root,
            allow_api_billing=allow_api_billing,
            provider="openai",
        )
        completed = False
        failed = False
        try:
            lines.process.stdin.write(prompt.encode())
            await lines.process.stdin.drain()
            lines.process.stdin.close()
            async for message in lines.messages():
                kind = message.get("type")
                if kind in {"item.started", "item.updated", "item.completed"}:
                    item = message.get("item")
                    if not isinstance(item, dict):
                        raise NativeConnectionError("Codex returned an invalid task item.")
                    run.event("item", {"stage": kind, "item": item})
                    if kind == "item.completed" and item.get("type") == "agent_message":
                        run.text(item.get("text"))
                elif kind == "turn.completed":
                    completed = True
                    run.event("usage", {"usage": message.get("usage"), "cost_usd": None})
                elif kind in {"turn.failed", "error"}:
                    failed = True
            await lines.process.wait()
            if lines.process.returncode or not completed or failed:
                raise NativeConnectionError("Codex did not report a successful native result.")
            run.state("completed")
        finally:
            await lines.close()

    async def _codex(self, run, program, prompt, allow_api_billing):
        done = asyncio.get_running_loop().create_future()

        async def message(rpc, data):
            method, params = data.get("method"), data.get("params") or {}
            if not isinstance(params, dict):
                raise NativeConnectionError("Codex returned an invalid event.")
            if "id" in data:
                return await self._approval(run, rpc, data)
            if params.get("threadId") != run.thread:
                return
            if method == "turn/started":
                run.turn = params.get("turn", {}).get("id")
            elif method == "turn/completed":
                turn = params.get("turn", {})
                if turn.get("id") == run.turn and not done.done():
                    done.set_result(turn.get("status"))
            elif method == "item/agentMessage/delta":
                run.text(params.get("delta"))
            elif method in {"item/started", "item/completed"}:
                item = bounded(params.get("item", {}))
                if len(run.items) >= 20:
                    run.items.pop(next(iter(run.items)))
                run.items[item.get("id", "")] = item
                run.event("item", {"stage": method, "item": item})
            elif method == "thread/tokenUsage/updated":
                run.event("usage", {"usage": params.get("tokenUsage"), "cost_usd": None})
            elif method == "serverRequest/resolved":
                resolved = [
                    key for key, value in run.pending.items() if value == params.get("requestId")
                ]
                for key in resolved:
                    run.pending.pop(key)
                    run.approvals.pop(key, None)
                    run.event("approval_resolved", {"id": key, "decision": "native_resolved"})
                if resolved and not run.pending:
                    run.state("running")

        # Discovery uses only the official config endpoint; never open auth files.
        rpc = await native.codex_open(program, self.root, allow_api_billing=allow_api_billing)
        run.rpc = rpc
        disabled = await native.codex_disabled_mcp(rpc, self.root)
        await rpc.close()
        run.rpc = None
        rpc = await native.codex_open(
            program, self.root, message, allow_api_billing=allow_api_billing, extra=disabled
        )
        run.rpc = rpc
        account = await native.codex_account(rpc)
        if not account["authenticated"] or (
            account["auth_kind"] != "subscription" and not allow_api_billing
        ):
            raise NativeConnectionError("Native authentication changed; no task was sent.")
        catalog = await self._codex_models(program, rpc)
        if run.model not in {row["id"] for row in catalog["models"]}:
            raise NativeConnectionError(
                "Choose a Codex model from the native model list before starting."
            )
        # The same explicit overrides apply when the server reloads project config
        # for thread creation, including newly discovered configured MCP names.
        current = await native.codex_disabled_mcp(rpc, self.root, require_disabled=True)
        overrides = {**native.CODEX_CONFIG, **disabled, **current}
        # Read-only commands run inside the native sandbox without prompting for
        # approval. Escalation is unavailable; unexpected requests are still denied.
        approval_policy = "never" if run.permission == "read-only" else "untrusted"
        params = {
            "cwd": str(self.root),
            "modelProvider": "openai",
            "approvalPolicy": approval_policy,
            "approvalsReviewer": "user",
            "sandbox": run.permission,
            "config": overrides,
            "ephemeral": True,
        }
        if run.model:
            params["model"] = run.model
        thread = await rpc.call("thread/start", params)
        run.thread = thread.get("thread", {}).get("id")
        if not isinstance(run.thread, str) or not run.thread:
            raise NativeConnectionError("Codex did not create a task thread.")
        policy = (
            {"type": "readOnly", "networkAccess": False}
            if run.permission == "read-only"
            else {
                "type": "workspaceWrite",
                "writableRoots": [str(self.root)],
                "networkAccess": False,
                "excludeTmpdirEnvVar": True,
                "excludeSlashTmp": True,
            }
        )
        started = await rpc.call(
            "turn/start",
            {
                "threadId": run.thread,
                "input": [{"type": "text", "text": prompt}],
                "cwd": str(self.root),
                "approvalPolicy": approval_policy,
                "approvalsReviewer": "user",
                "sandboxPolicy": policy,
            },
        )
        identifier = started.get("turn", {}).get("id")
        if not isinstance(identifier, str) or (run.turn and identifier != run.turn):
            raise NativeConnectionError("Codex returned an inconsistent task turn.")
        run.turn = identifier
        await asyncio.wait({done, rpc.failure}, return_when=asyncio.FIRST_COMPLETED)
        if not done.done():
            raise rpc.failure.result()
        status = done.result()
        if status == "completed":
            run.state("completed")
        elif status == "interrupted":
            run.state("cancelled")
        else:
            raise NativeConnectionError("Codex reported that the native task failed.")

    async def _approval(self, run, rpc, data):
        method, params, identifier = data["method"], data.get("params", {}), data["id"]
        supported = method in {
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
        }
        matches = params.get("threadId") == run.thread and params.get("turnId") == run.turn
        if not supported:
            await native.ignore_requests(rpc, data)
            run.event(
                "notice",
                {"message": "An unsupported native request was declined.", "method": method},
            )
            return
        allowed = matches and run.permission == "workspace-write"
        for name in ("cwd", "grantRoot"):
            value = params.get(name)
            if value:
                if not isinstance(value, str):
                    allowed = False
                else:
                    path = await asyncio.to_thread(Path(value).resolve)
                    if not path.is_relative_to(self.root):
                        allowed = False
        if not allowed:
            await rpc.lines.send({"id": identifier, "result": {"decision": "decline"}})
            run.event(
                "notice",
                {"message": "Native approval exceeded this run's permissions and was declined."},
            )
            return
        if len(run.pending) >= 8:
            raise NativeConnectionError("Too many pending native approvals.")
        approval_id = uuid4().hex
        details = bounded(params)
        details["item"] = run.items.get(params.get("itemId"))
        row = {
            "id": approval_id,
            "method": method,
            "command": bounded(params.get("command")),
            "cwd": bounded(params.get("cwd")),
            "reason": bounded(params.get("reason")),
            "details": details,
        }
        run.pending[approval_id] = identifier
        run.approvals[approval_id] = row
        run.event("approval", row)
        run.state("awaiting_approval")

    async def approve(self, identifier, approval_id, decision):
        run = self._run(identifier)
        if decision not in {"accept", "decline"}:
            raise ValueError("Native approval decision must be accept or decline.")
        if (
            run.status not in ACTIVE
            or approval_id not in run.pending
            or approval_id in run.answering
            or not run.rpc
        ):
            raise ValueError("This native approval is no longer pending.")
        rpc, native_id = run.rpc, run.pending[approval_id]
        # The approval stays recorded until the CLI has the decision; `answering`
        # keeps it one-shot while that delivery is in flight.
        run.answering.add(approval_id)
        try:
            await rpc.lines.send({"id": native_id, "result": {"decision": decision}})
        except (OSError, RuntimeError, AttributeError) as exc:
            # A broken pipe or closed process can never resolve this request. Fail the
            # run now instead of leaving it waiting for its time limit.
            error = NativeConnectionError(
                "The native CLI stopped before it received this approval decision. "
                "The task was stopped; start it again."
            )
            rpc.fail(error)
            raise error from exc
        finally:
            run.answering.discard(approval_id)
        run.pending.pop(approval_id, None)
        run.approvals.pop(approval_id, None)
        run.event("approval_resolved", {"id": approval_id, "decision": decision})
        if not run.pending and run.status in ACTIVE:
            run.state("running")
        return run.snapshot()

    async def _claude(self, run, program, prompt, allow_api_billing):
        lines = await Lines.open(
            native.claude_command(program, run.permission, run.model),
            self.root,
            allow_api_billing=allow_api_billing,
            provider="anthropic",
        )
        result = None
        try:
            lines.process.stdin.write(prompt.encode())
            await lines.process.stdin.drain()
            lines.process.stdin.close()
            async for message in lines.messages():
                kind = message.get("type")
                if kind == "stream_event":
                    delta = message.get("event", {}).get("delta", {})
                    if delta.get("type") == "text_delta":
                        run.text(delta.get("text"))
                elif kind == "assistant":
                    for item in message.get("message", {}).get("content", []):
                        if item.get("type") == "tool_use":
                            run.event("item", {"stage": "tool", "item": item})
                elif kind == "result":
                    result = message
                    if isinstance(message.get("result"), str) and not run.output:
                        run.text(message["result"])
                    run.event("usage", {"usage": message.get("usage"), "cost_usd": None})
            await lines.process.wait()
            if lines.process.returncode or not result or result.get("is_error") is not False:
                raise NativeConnectionError(
                    "Claude Code did not report a successful native result."
                )
            run.state("completed")
        finally:
            await lines.close()

    async def cancel(self, identifier):
        run = self._run(identifier)
        if run.task and not run.task.done():
            if run.rpc and run.thread and run.turn:
                with contextlib.suppress(Exception):
                    await run.rpc.call(
                        "turn/interrupt", {"threadId": run.thread, "turnId": run.turn}, seconds=2
                    )
            run.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await run.task
            if run.status in ACTIVE:
                run.state("cancelled")
        return run.snapshot()

    async def close(self):
        self.closed = True
        async with self.lock:
            for run in self.runs.values():
                await self.cancel(run.id)
            for attempt in self.logins.values():
                await attempt.cancel()
