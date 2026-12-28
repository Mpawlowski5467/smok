"""Bounded stdio transport; credentials remain inside the installed native CLI."""

import asyncio
import contextlib
import json
import os

from smok.process import terminate_process_group

from .errors import NativeConnectionError

MAX_LINE = 1_048_576
MAX_STREAM = 32 * MAX_LINE


BILLING_KEYS = {
    "openai": {"OPENAI_API_KEY"},
    "anthropic": {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"},
}


def native_environment(allow_api_billing=False, provider=None):
    # Never pass the host's unrelated credentials, Python/Node injection controls,
    # or provider redirects to an external agent. Native CLI login stores stay native.
    names = {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "SYSTEMROOT",
        "WINDIR",
    }
    if allow_api_billing:
        # Each CLI receives only its own provider's key, never the other's.
        for name in [provider] if provider else BILLING_KEYS:
            names.update(BILLING_KEYS[name])
    result = {name: value for name, value in os.environ.items() if name in names}
    result["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    result["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] = "1"
    return result


class Lines:
    def __init__(self, process):
        self.process = process
        self.total = 0
        self.stderr_task = asyncio.create_task(self._discard_stderr())

    @classmethod
    async def open(cls, argv, root, *, allow_api_billing=False, provider=None):
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=root,
                env=native_environment(allow_api_billing, provider),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                limit=MAX_LINE + 1,
            )
        except OSError as exc:
            raise NativeConnectionError("Could not launch the official native CLI.") from exc
        return cls(process)

    async def _discard_stderr(self):
        # Native diagnostics can include environment or account details. Do not
        # forward or retain them; structured protocol errors supply UI diagnostics.
        while await self.process.stderr.read(8192):
            pass

    async def send(self, message):
        data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        if len(data) > MAX_LINE:
            raise ValueError("Native agent request exceeds the message limit.")
        self.process.stdin.write(data)
        await self.process.stdin.drain()

    async def messages(self):
        while True:
            try:
                data = await self.process.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError) as exc:
                raise NativeConnectionError(
                    "Native agent exceeded the message size limit."
                ) from exc
            if not data:
                return
            self.total += len(data)
            if len(data) > MAX_LINE or self.total > MAX_STREAM:
                raise NativeConnectionError("Native agent exceeded the output limit.")
            if not data.endswith(b"\n"):
                raise NativeConnectionError("Native agent returned an incomplete message.")
            try:
                message = json.loads(data)
            except (ValueError, UnicodeError) as exc:
                raise NativeConnectionError("Native agent returned invalid JSON.") from exc
            if not isinstance(message, dict):
                raise NativeConnectionError("Native agent returned an invalid message.")
            yield message

    async def close(self):
        await terminate_process_group(self.process)
        self.stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.stderr_task


class Rpc:
    def __init__(self, lines, handler):
        self.lines = lines
        self.handler = handler
        self.pending = {}
        self.sequence = 0
        self.failure = asyncio.get_running_loop().create_future()
        self.reader = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, argv, root, handler, *, allow_api_billing=False):
        # Only the Codex app-server speaks this protocol.
        lines = await Lines.open(argv, root, allow_api_billing=allow_api_billing, provider="openai")
        rpc = cls(lines, handler)
        try:
            await rpc.call(
                "initialize",
                {"clientInfo": {"name": "smok_local", "title": "Smok", "version": "0.12.2"}},
            )
            await rpc.lines.send({"method": "initialized", "params": {}})
            return rpc
        except BaseException:
            await rpc.close()
            raise

    async def _read(self):
        error = NativeConnectionError("Native agent disconnected before completing the request.")
        try:
            async for message in self.lines.messages():
                identifier = message.get("id")
                if "method" in message:
                    await self.handler(self, message)
                elif isinstance(identifier, str) and identifier in self.pending:
                    future = self.pending.pop(identifier)
                    if future.done():
                        continue
                    if "error" in message:
                        # Avoid reflecting unbounded native payloads or login details.
                        future.set_exception(
                            NativeConnectionError("Native agent rejected the request.")
                        )
                    else:
                        result = message.get("result")
                        if not isinstance(result, dict):
                            future.set_exception(
                                NativeConnectionError("Native agent returned an invalid result.")
                            )
                        else:
                            future.set_result(result)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            error = exc
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(error)
            self.pending.clear()
            if not self.failure.done():
                self.failure.set_result(error)

    async def call(self, method, params=None, *, seconds=20):
        if self.failure.done():
            raise self.failure.result()
        self.sequence += 1
        identifier = f"smok-{self.sequence}"
        future = asyncio.get_running_loop().create_future()
        self.pending[identifier] = future
        try:
            await self.lines.send({"id": identifier, "method": method, "params": params or {}})
            async with asyncio.timeout(seconds):
                return await future
        except TimeoutError as exc:
            raise NativeConnectionError(
                "The native CLI did not respond within the request limit."
            ) from exc
        finally:
            self.pending.pop(identifier, None)

    def fail(self, error):
        """Report a connection that can no longer carry requests to everyone waiting on it."""
        if not self.failure.done():
            self.failure.set_result(error)
        for future in self.pending.values():
            if not future.done():
                future.set_exception(error)

    async def close(self):
        self.reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.reader
        await self.lines.close()
