"""Provider-owned browser pages and bounded OpenRouter PKCE authorization.

The callback has its own ephemeral loopback listener. It needs neither a Smok
cookie in the external browser nor an exception to Smok's authenticated API.
Authorization codes, verifiers and keys never enter snapshots or request logs.
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import secrets
import sys
import webbrowser
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx

AUTH_SECONDS = 300
# A key OpenRouter has already created cannot be stored while Smok is busy. It is
# then held in memory, and only there, and saved as soon as Smok is idle.
SAVE_SECONDS = 1800
SAVE_RETRY_SECONDS = 1.0
SAVE_PENDING = (
    "OpenRouter authorized Smok. The new key is saved as soon as the current action "
    "finishes; keep Smok open."
)
SAVE_FAILED = (
    "Could not finish OpenRouter authorization or securely save its key. "
    "Retry sign-in; review unused keys in the OpenRouter console."
)


class SaveDeferred(Exception):
    """Storage has to wait until Smok is idle; the created key is still valid."""


async def open_browser(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only a provider's secure sign-in page can be opened.")
    try:
        async with asyncio.timeout(8):
            if sys.platform == "darwin":
                process = await asyncio.create_subprocess_exec(
                    "/usr/bin/open",
                    url,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    return await process.wait() == 0
                finally:
                    if process.returncode is None:
                        process.kill()
                        await process.wait()
            return bool(await asyncio.to_thread(webbrowser.open, url, new=2))
    except (OSError, TimeoutError):
        return False


def timestamp():
    return datetime.now(UTC).isoformat()


class OpenRouterAuthorization:
    def __init__(
        self,
        save_key,
        *,
        transport=None,
        seconds=AUTH_SECONDS,
        save_seconds=SAVE_SECONDS,
        retry_seconds=SAVE_RETRY_SECONDS,
    ):
        self.save_key, self.transport, self.seconds = save_key, transport, seconds
        self.save_seconds, self.retry_seconds = save_seconds, retry_seconds
        self.flows = {}
        self.lock = asyncio.Lock()
        self.closed = False

    @property
    def busy(self):
        return any(flow["view"]["status"] == "waiting" for flow in self.flows.values())

    def snapshot(self, identifier):
        if identifier not in self.flows:
            raise ValueError("Unknown sign-in attempt.")
        return dict(self.flows[identifier]["view"])

    def snapshots(self):
        return [self.snapshot(identifier) for identifier in self.flows]

    async def start(self):
        async with self.lock:
            if self.closed:
                raise ValueError("Smok is shutting down.")
            for flow in self.flows.values():
                if flow["view"]["status"] == "waiting":
                    return {**self.snapshot(flow["view"]["id"]), "reused": True}
            identifier = "oauth-" + uuid4().hex
            verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .rstrip(b"=")
                .decode()
            )
            view = {
                "id": identifier,
                "provider": "openrouter",
                "kind": "browser",
                "status": "waiting",
                "url": None,
                "opened": False,
                "command": None,
                "message": "Finish authorization in your browser. "
                "OpenRouter usage is billed to your credits.",
                "error": None,
                "authenticated": False,
                "auth_kind": "none",
                "pending_save": False,
                "created_at": timestamp(),
                "updated_at": timestamp(),
            }
            flow = {
                "view": view,
                "verifier": verifier,
                "state": state,
                "key": None,
                "claimed": False,
                "path": "/callback/" + secrets.token_urlsafe(24),
                "handlers": set(),
                "server": None,
                "task": None,
            }
            self.flows[identifier] = flow
            try:
                server = await asyncio.start_server(
                    lambda reader, writer: self._callback(flow, reader, writer),
                    "127.0.0.1",
                    0,
                    limit=8192,
                )
                flow["server"] = server
                port = server.sockets[0].getsockname()[1]
                flow["host"] = f"127.0.0.1:{port}"
                view["url"] = "https://openrouter.ai/auth?" + urlencode(
                    {
                        "callback_url": f"http://127.0.0.1:{port}{flow['path']}",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "state": state,
                    }
                )
                flow["task"] = asyncio.create_task(self._expire(flow))
                view["opened"] = await open_browser(view["url"])
            except BaseException:
                await self._stop(
                    flow, "failed", "Could not start browser authorization. Try again."
                )
                raise
            while len(self.flows) > 20:
                self.flows.pop(next(iter(self.flows)))
            return self.snapshot(identifier)

    async def _expire(self, flow):
        await asyncio.sleep(self.seconds)
        await self._stop(flow, "timed_out", "Sign-in expired. Select the provider to try again.")

    async def _stop(self, flow, status, message):
        if flow["view"]["status"] != "waiting":
            return
        flow["view"].update(
            status=status, message=message, url=None, pending_save=False, updated_at=timestamp()
        )
        flow["verifier"] = flow["state"] = flow["key"] = None
        if status == "completed":
            flow["view"].update(authenticated=True, auth_kind="api")
        if status == "failed":
            flow["view"]["error"] = message
        if flow["server"]:
            flow["server"].close()
        tasks = [
            task
            for task in [flow["task"], *flow["handlers"]]
            if task and task is not asyncio.current_task() and not task.done()
        ]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        # A server's wait_closed also waits for its clients on recent Python.
        # The current callback must send its response and close first.
        if flow["server"] and asyncio.current_task() not in flow["handlers"]:
            await flow["server"].wait_closed()

    def _defer(self, flow, key):
        """Keep a created key in memory, never in a snapshot or file, until it can be saved."""
        if self.closed or flow["view"]["status"] != "waiting":
            return False
        expiry = flow["task"]
        flow["key"] = key
        flow["verifier"] = flow["state"] = None
        flow["view"].update(
            url=None, pending_save=True, message=SAVE_PENDING, updated_at=timestamp()
        )
        # The browser step is over: accept no further callback and stop its expiry clock.
        if flow["server"]:
            flow["server"].close()
        flow["task"] = asyncio.create_task(self._save_later(flow))
        if expiry and not expiry.done():
            expiry.cancel()
        return True

    async def _save_later(self, flow):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.save_seconds
        while True:
            await asyncio.sleep(self.retry_seconds)
            try:
                await self.save_key(flow["key"])
            except SaveDeferred:
                if loop.time() < deadline:
                    continue
                return await self._stop(
                    flow,
                    "failed",
                    "Smok stayed busy, so the new OpenRouter key could not be saved. Sign in "
                    "again while Smok is idle; remove the unused key in the OpenRouter console.",
                )
            except Exception:
                return await self._stop(flow, "failed", SAVE_FAILED)
            return await self._stop(
                flow, "completed", "OpenRouter connected. Discover models to finish setup."
            )

    async def cancel(self, identifier):
        self.snapshot(identifier)
        flow = self.flows[identifier]
        if flow["view"]["status"] == "waiting":
            await self._stop(
                flow,
                "cancelled",
                "Sign-in cancelled before the new key was saved. "
                "Remove the unused key in the OpenRouter console."
                if flow["key"]
                else "Sign-in cancelled.",
            )
        return self.snapshot(identifier)

    async def reopen(self, identifier):
        view = self.snapshot(identifier)
        if view["status"] != "waiting" or not view["url"]:
            raise ValueError("Start a new sign-in attempt first.")
        self.flows[identifier]["view"]["opened"] = await open_browser(view["url"])
        return self.snapshot(identifier)

    async def close(self):
        self.closed = True
        for identifier in list(self.flows):
            await self.cancel(identifier)

    async def _exchange(self, code, verifier):
        async with httpx.AsyncClient(
            timeout=15, follow_redirects=False, trust_env=False, transport=self.transport
        ) as client:
            async with client.stream(
                "POST",
                "https://openrouter.ai/api/v1/auth/keys",
                json={
                    "code": code,
                    "code_verifier": verifier,
                    "code_challenge_method": "S256",
                },
            ) as response:
                if response.status_code != 200:
                    raise ValueError("Authorization exchange failed.")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 16_000:
                        raise ValueError("Invalid authorization response.")
                data = json.loads(raw)
                key = data.get("key") if isinstance(data, dict) else None
                if (
                    not isinstance(key, str)
                    or not key
                    or len(key) > 4096
                    or any(ord(c) < 33 for c in key)
                ):
                    raise ValueError("Invalid authorization response.")
                return key

    async def _callback(self, flow, reader, writer):
        task = asyncio.current_task()
        flow["handlers"].add(task)
        status, message = (
            "400 Bad Request",
            "Invalid sign-in response. Return to Smok to try again.",
        )
        try:
            async with asyncio.timeout(25):
                raw = await reader.readuntil(b"\r\n\r\n")
                lines = raw.decode("ascii").split("\r\n")
                method, target, version = lines[0].split(" ")
                headers = [line.partition(":") for line in lines[1:] if line]
                hosts = [
                    value.strip() for name, sep, value in headers if sep and name.lower() == "host"
                ]
                parsed = urlsplit(target)
                query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
                valid = (
                    method == "GET"
                    and version in {"HTTP/1.0", "HTTP/1.1"}
                    and parsed.path == flow["path"]
                    and not parsed.netloc
                    and not parsed.scheme
                    and hosts == [flow["host"]]
                    and flow["view"]["status"] == "waiting"
                    and not flow["claimed"]
                )
                # OpenRouter omits state on denial. The unguessable callback path
                # still binds that denial to this attempt; success also needs state.
                states = query.get("state", [])
                valid_state = len(states) == 1 and secrets.compare_digest(
                    states[0], flow["state"] or ""
                )
                valid = valid and (valid_state or (not states and bool(query.get("error"))))
                if not valid:
                    raise ValueError("Invalid callback.")
                if query.get("error"):
                    await self._stop(
                        flow, "cancelled", "Authorization was declined. You can try again."
                    )
                    status, message = "200 OK", "Authorization declined. Return to Smok."
                else:
                    codes = query.get("code", [])
                    if len(codes) != 1 or not 1 <= len(codes[0]) <= 4096:
                        raise ValueError("Invalid callback.")
                    flow["claimed"] = True
                    key = None
                    held = (
                        "200 OK",
                        "OpenRouter authorized Smok. Return to Smok: the key is saved "
                        "once its current action finishes.",
                    )
                    try:
                        key = await self._exchange(codes[0], flow["verifier"])
                        await self.save_key(key)
                        key = None
                        await self._stop(
                            flow,
                            "completed",
                            "OpenRouter connected. Discover models to finish setup.",
                        )
                        status, message = (
                            "200 OK",
                            "OpenRouter is connected. Return to Smok to choose a model.",
                        )
                    except SaveDeferred:
                        # The key exists at the provider. Discarding it would orphan it.
                        if self._defer(flow, key):
                            status, message = held
                        key = None
                    except asyncio.CancelledError:
                        # Nor may this callback's time limit discard a key that exists.
                        if key is not None and self._defer(flow, key):
                            status, message = held
                        key = None
                        raise
                    except Exception:
                        await self._stop(flow, "failed", SAVE_FAILED)
                        status, message = (
                            "400 Bad Request",
                            "Authorization could not finish. Return to Smok for details.",
                        )
        except (
            ValueError,
            UnicodeError,
            asyncio.LimitOverrunError,
            asyncio.IncompleteReadError,
            TimeoutError,
        ):
            pass
        finally:
            body = (
                "<!doctype html><html><head><title>Smok sign-in</title></head>"
                "<body><h1>Smok sign-in</h1><p>" + message + "</p></body></html>"
            ).encode()
            response = (
                f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\nCache-Control: no-store\r\n"
                "Referrer-Policy: no-referrer\r\n"
                "Content-Security-Policy: default-src 'none'; frame-ancestors 'none'\r\n"
                "X-Content-Type-Options: nosniff\r\n\r\n"
            ).encode() + body
            with contextlib.suppress(OSError, ConnectionError, TimeoutError):
                writer.write(response)
                await asyncio.wait_for(writer.drain(), 2)
            writer.close()
            with contextlib.suppress(OSError, ConnectionError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), 2)
            flow["handlers"].discard(task)
