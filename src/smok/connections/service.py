"""Accounts signed in through the official Codex and Claude Code CLIs, and their models."""

import asyncio
import shutil
from pathlib import Path

from . import native
from .authentication import LOGIN_ACTIVE, NativeLogin
from .errors import NativeConnectionError

PROVIDERS = {"codex": ("Codex", "codex"), "claude-code": ("Claude Code", "claude")}


class ExternalConnections:
    def __init__(self, root: Path, *, executables=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Account connections require an existing project directory.")
        self.executables = executables or {}
        self.lock = asyncio.Lock()
        self.logins = {}
        self.closed = False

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

    async def _account(self, provider, program):
        if provider == "claude-code":
            return await native.claude_account(program, self.root)
        rpc = await native.codex_open(program, self.root)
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
                    row["error"] = "Signed in with an API key. Sign in with a subscription instead."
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
            if self.closed:
                raise NativeConnectionError("This connection is closed.")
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

    async def close(self):
        self.closed = True
        async with self.lock:
            for attempt in self.logins.values():
                await attempt.cancel()
