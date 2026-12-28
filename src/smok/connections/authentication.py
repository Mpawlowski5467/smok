"""Track official CLI-owned browser sign-in without reading native credentials."""

import asyncio
import contextlib
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from smok.process import terminate_process_group

from . import native
from .errors import NativeConnectionError
from .transport import native_environment

LOGIN_SECONDS = 300
LOGIN_ACTIVE = {"starting", "waiting"}


def now():
    return datetime.now(UTC).isoformat()


def codex_login_url(value):
    """Expose only the official authorization page, never credential-bearing URLs."""
    try:
        parsed = urlsplit(value) if isinstance(value, str) and len(value) < 16_000 else None
        if (
            parsed is None
            or parsed.scheme != "https"
            or parsed.hostname not in {"auth.openai.com", "chatgpt.com", "auth.chatgpt.com"}
            or parsed.port not in {None, 443}
            or parsed.username
            or parsed.password
            or parsed.fragment
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or {key.lower() for key in parse_qs(parsed.query)}.intersection(
                {"access_token", "id_token", "refresh_token", "api_key", "authorization"}
            )
        ):
            raise ValueError
    except ValueError as exc:
        raise NativeConnectionError("Codex returned an unsupported login URL.") from exc
    return value


@dataclass
class NativeLogin:
    provider: str
    id: str = field(default_factory=lambda: uuid4().hex)
    status: str = "starting"
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    url: str | None = None
    error: str | None = None
    opened: bool = False
    authenticated: bool = False
    auth_kind: str = "none"
    rpc: object = None
    process: object = None
    task: asyncio.Task | None = None
    native_id: str | None = None
    completion: asyncio.Future | None = None
    # A completion can arrive in the same read batch as account/login/start's reply.
    early_completions: dict = field(default_factory=dict)

    def state(self, status, error=None):
        self.status, self.error = status, error
        self.updated_at = now()
        if status not in LOGIN_ACTIVE:
            self.url = None

    def snapshot(self):
        messages = {
            "starting": "Starting the official account sign-in flow.",
            "waiting": (
                "Complete sign-in in your browser. Smok will detect completion automatically."
            ),
            "completed": "Account connected. Native agent runs can use your account's access.",
            "failed": "Sign-in did not complete. You can try again.",
            "cancelled": "Sign-in cancelled.",
            "timed_out": "Sign-in expired after five minutes. Start again to continue.",
        }
        return {
            "id": self.id,
            "provider": self.provider,
            "kind": "browser",
            "status": self.status,
            "url": self.url,
            "command": "codex login" if self.provider == "codex" else "claude auth login",
            "message": messages[self.status],
            "error": self.error,
            "opened": self.opened,
            "authenticated": self.authenticated,
            "auth_kind": self.auth_kind,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    async def _message(self, rpc, message):
        if "id" in message:
            await native.ignore_requests(rpc, message)
            return
        if message.get("method") != "account/login/completed":
            return
        params = message.get("params")
        if not isinstance(params, dict):
            return
        identifier = params.get("loginId")
        if not isinstance(identifier, str) or len(identifier) > 200:
            return
        # Do not retain a native error string: it may include account or token details.
        succeeded = params.get("success") is True
        if self.native_id is None and len(self.early_completions) < 10:
            self.early_completions[identifier] = succeeded
        elif identifier == self.native_id and self.completion and not self.completion.done():
            self.completion.set_result(succeeded)

    async def start(self, program, root):
        try:
            async with asyncio.timeout(30):
                if self.provider == "codex":
                    self.completion = asyncio.get_running_loop().create_future()
                    self.rpc = await native.codex_open(program, root, self._message)
                    result = await self.rpc.call("account/login/start", {"type": "chatgpt"})
                    self.url = codex_login_url(result.get("authUrl"))
                    identifier = result.get("loginId")
                    if not isinstance(identifier, str) or not identifier or len(identifier) > 200:
                        raise NativeConnectionError("Codex returned an invalid login identifier.")
                    self.native_id = identifier
                    if identifier in self.early_completions:
                        self.completion.set_result(self.early_completions[identifier])
                    self.early_completions.clear()
                else:
                    # The unmodified CLI owns its browser launch and credential storage.
                    # Never inspect stdout/stderr for authorization codes, links or tokens.
                    environment = native_environment()
                    for name in (
                        "DISPLAY",
                        "WAYLAND_DISPLAY",
                        "XDG_RUNTIME_DIR",
                        "DBUS_SESSION_BUS_ADDRESS",
                    ):
                        if name in os.environ:
                            environment[name] = os.environ[name]
                    self.process = await asyncio.create_subprocess_exec(
                        *native.claude_base(program),
                        "auth",
                        "login",
                        "--claudeai",
                        cwd=root,
                        env=environment,
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    self.opened = True
                self.state("waiting")
                self.task = asyncio.create_task(self._drive(program, root))
        except BaseException as exc:
            message = (
                str(exc)
                if isinstance(exc, NativeConnectionError)
                else "Could not start the official sign-in flow. Check the CLI installation."
            )
            self.state(
                "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed", message
            )
            await self._cleanup(cancel=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise NativeConnectionError(message) from exc

    async def _drive(self, program, root):
        try:
            async with asyncio.timeout(LOGIN_SECONDS):
                if self.provider == "codex":
                    done, _ = await asyncio.wait(
                        (self.completion, self.rpc.failure), return_when=asyncio.FIRST_COMPLETED
                    )
                    if self.completion not in done or not self.completion.result():
                        raise NativeConnectionError("Codex sign-in was not completed successfully.")
                    account = await native.codex_account(self.rpc)
                else:
                    if await self.process.wait() != 0:
                        raise NativeConnectionError(
                            "Claude Code sign-in did not complete. "
                            "Retry or run claude auth login in a terminal."
                        )
                    account = await native.claude_account(program, root)
                self.authenticated = account["authenticated"]
                self.auth_kind = account["auth_kind"]
                if not self.authenticated or self.auth_kind != "subscription":
                    raise NativeConnectionError(
                        "The official CLI did not confirm subscription sign-in. "
                        "Check your selected account."
                    )
                self.state("completed")
        except TimeoutError:
            self.state("timed_out")
        except asyncio.CancelledError:
            self.state("cancelled")
        except NativeConnectionError as exc:
            self.state("failed", str(exc)[:300])
        except Exception:
            self.state("failed", "Could not confirm sign-in with the official CLI. Try again.")
        finally:
            await self._cleanup(cancel=self.status != "completed")

    async def _cleanup(self, *, cancel=False):
        # Any sign-in attempt may have changed the account; model requests check it again.
        native.forget_preflight(self.provider)
        if self.rpc:
            rpc, self.rpc = self.rpc, None
            if cancel and self.native_id:
                with contextlib.suppress(Exception):
                    await rpc.call("account/login/cancel", {"loginId": self.native_id}, seconds=2)
            await rpc.close()
        if self.process:
            process, self.process = self.process, None
            await terminate_process_group(process)
        if self.completion and not self.completion.done():
            self.completion.cancel()
        self.early_completions.clear()

    async def cancel(self):
        if self.task and not self.task.done():
            if self.status in LOGIN_ACTIVE:
                self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        # A task cancelled before it enters _drive does not execute its finally block.
        if self.status in LOGIN_ACTIVE:
            self.state("cancelled")
            await self._cleanup(cancel=True)
        return self.snapshot()
