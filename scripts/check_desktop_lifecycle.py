"""Exercise bundled sidecar parent-death and SIGTERM cleanup with a loopback fixture."""

import argparse
import contextlib
import hashlib
import json
import os
import selectors
import signal
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from smok import __version__
from smok.journal import Journal

ROOT = Path(__file__).resolve().parents[1]
COMMAND = (
    "echo $$ > .smok/lifecycle/leader.pid; "
    "/bin/sleep 600 & child=$!; "
    'echo "$child" > .smok/lifecycle/descendant.pid; wait "$child"'
)


class CheckFailed(ValueError):
    """Only fixed, non-sensitive diagnostic messages may be exposed."""


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def wait_until(predicate, message, *, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.1)
    raise CheckFailed(message)


def running(pid):
    # An orphan can briefly remain a zombie before init reaps it; it cannot execute.
    result = subprocess.run(
        ["/bin/ps", "-p", str(pid), "-o", "stat="],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    state = result.stdout.strip()
    return bool(state) and not state.startswith("Z")


class Fixture(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FixtureHandler)
        self.requests = 0
        self.invalid_request = False


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/v1/chat/completions" or not 0 < length <= 1_000_000:
            self.server.invalid_request = True
            self.send_error(400)
            return
        payload = json.loads(self.rfile.read(length))
        self.server.requests += 1
        if self.headers.get("Authorization") or payload.get("model") != "fixture":
            self.server.invalid_request = True
            self.send_error(400)
            return
        if self.server.requests == 1:
            names = {item["function"]["name"] for item in payload.get("tools", [])}
            if "start_process" not in names:
                self.server.invalid_request = True
                self.send_error(400)
                return
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "lifecycle-job",
                        "type": "function",
                        "function": {
                            "name": "start_process",
                            "arguments": json.dumps({"command": COMMAND, "timeout_seconds": 600}),
                        },
                    }
                ]
            }
            reason = "tool_calls"
        else:
            delta, reason = {"content": "Fixture background job started."}, "stop"
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]},
            {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 8}},
        ]
        body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
        raw = (body + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


def check_case(server, mode):
    started = time.monotonic()
    # No inherited credentials, proxy configuration, provider URLs, or user settings.
    environment = {"PATH": os.defpath, "LANG": "en_US.UTF-8"}
    process, sentinel = None, None
    leader = descendant = None
    with tempfile.TemporaryDirectory(prefix="smok-lifecycle-") as temporary:
        workspace = Path(temporary).resolve()
        environment["SMOK_PROJECTS_DATA"] = str(workspace / "project-registry")
        metadata = workspace / ".smok/lifecycle"
        metadata.mkdir(parents=True, mode=0o700)
        fixture = Fixture()
        thread = threading.Thread(target=fixture.serve_forever, daemon=True)
        thread.start()
        config = metadata / "fixture.json"
        config.write_text(
            json.dumps(
                {
                    "providers": {
                        "lifecycle": {
                            "adapter": "openai_compat",
                            "base_url": f"http://127.0.0.1:{fixture.server_port}/v1",
                            "api_key_env": "SMOK_LIFECYCLE_UNUSED_KEY",
                            "local": True,
                            "repo_map_tokens": 0,
                            "max_output_tokens": 128,
                        }
                    }
                }
            )
        )
        try:
            sentinel = subprocess.Popen(
                ["/bin/sleep", "600"], env=environment, start_new_session=True
            )
            with (metadata / "stderr.log").open("w+") as stderr:
                process = subprocess.Popen(
                    [
                        str(server),
                        "--workspace",
                        str(workspace),
                        "--config",
                        str(config),
                        "--model",
                        "lifecycle/fixture",
                        "--native",
                        "--port",
                        "0",
                        "--parent-pid",
                        str(sentinel.pid),
                    ],
                    cwd=workspace,
                    env=environment,
                    stdout=subprocess.PIPE,
                    stderr=stderr,
                    text=True,
                    start_new_session=True,
                )
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    require(selector.select(timeout=30), "Sidecar readiness timed out.")
                launch = json.loads(process.stdout.readline(8192))
                url = urlsplit(launch["url"])
                require(
                    url.scheme == "http" and url.hostname == "127.0.0.1" and url.port,
                    "Sidecar did not bind to loopback.",
                )
                origin = f"http://{url.netloc}"
                with httpx.Client(
                    base_url=origin, headers={"origin": origin}, timeout=10, trust_env=False
                ) as client:
                    response = client.post(
                        "/api/login", json={"token": parse_qs(url.fragment)["token"][0]}
                    )
                    require(response.status_code == 200, "Sidecar login failed.")
                    response = client.post("/api/sessions", json={})
                    require(response.status_code == 200, "Fixture session creation failed.")
                    session = response.json()["id"]
                    path = f"/api/sessions/{session}"
                    require(
                        client.post(
                            path + "/actions",
                            json={"action": "prompt", "data": {"prompt": "Start fixture job."}},
                        ).status_code
                        == 202,
                        "Fixture turn did not start.",
                    )
                    pending = wait_until(
                        lambda: client.get(path).json().get("pending"),
                        "Background job did not request approval.",
                    )
                    require(
                        len(pending) == 1
                        and pending[0]["name"] == "start_process"
                        and pending[0]["arguments"]["command"] == COMMAND,
                        "Approval did not describe the exact fixture job.",
                    )
                    require(
                        client.post(
                            path + "/approvals",
                            json={"request_id": pending[0]["request_id"], "decision": "allow"},
                        ).status_code
                        == 200,
                        "Fixture job approval failed.",
                    )
                    wait_until(
                        lambda: (
                            (metadata / "leader.pid").exists()
                            and (metadata / "descendant.pid").exists()
                            and (metadata / "descendant.pid").read_text().strip()
                        ),
                        "Fixture job did not create its descendant.",
                    )
                    leader = int((metadata / "leader.pid").read_text())
                    descendant = int((metadata / "descendant.pid").read_text())
                    require(
                        leader > 1
                        and descendant > 1
                        and running(leader)
                        and running(descendant)
                        and os.getpgid(leader) == leader
                        and os.getpgid(descendant) == leader,
                        "Fixture process group is not running.",
                    )

                    def completed_turn():
                        view = client.get(path).json()
                        jobs = view.get("jobs", {}).get("jobs", [])
                        return (
                            not view["busy"] and len(jobs) == 1 and jobs[0]["status"] == "running"
                        )

                    wait_until(completed_turn, "Fixture turn did not leave one running job.")
                    require(fixture.requests == 2, "Fixture used an unexpected request count.")
                    require(not fixture.invalid_request, "Invalid loopback fixture request.")
                    shutdown_started = time.monotonic()
                    if mode == "parent_death":
                        sentinel.kill()
                        sentinel.wait(timeout=5)  # Reap it so kill(pid, 0) reports it absent.
                    else:
                        process.terminate()
                    try:
                        process.wait(timeout=25)
                    except subprocess.TimeoutExpired as exc:
                        raise CheckFailed("Sidecar did not exit after shutdown trigger.") from exc
                    shutdown_seconds = time.monotonic() - shutdown_started
                    require(
                        process.returncode in {0, -signal.SIGTERM}, "Sidecar exit was abnormal."
                    )
                with socket.socket() as connection:
                    connection.settimeout(2)
                    require(
                        connection.connect_ex(("127.0.0.1", url.port)) != 0,
                        "Sidecar listener survived shutdown.",
                    )
                wait_until(
                    lambda: not running(leader) and not running(descendant),
                    "Background process or descendant survived sidecar shutdown.",
                    seconds=5,
                )
                journal = Journal(workspace, resume=session)
                try:
                    require(journal.loaded["turns"] == 1, "Final session state was not saved.")
                finally:
                    journal.close()
                stderr.seek(0)
                errors = stderr.read()
                require(
                    "Traceback" not in errors and "ERROR" not in errors,
                    "Sidecar logged an error during lifecycle check.",
                )
            return {
                "mode": mode,
                "passed": True,
                "fixture_requests": fixture.requests,
                "external_inference_requests": 0,
                "shutdown_seconds": round(shutdown_seconds, 3),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "checks": [
                    "authenticated API session",
                    "exact background-job approval",
                    "live shell and descendant in owned process group",
                    "sidecar exited",
                    "loopback listener closed",
                    "shell and descendant stopped",
                    "journal writer lock released",
                    "final session state readable",
                    "no logged server errors",
                ],
            }
        finally:
            stop_process(process)
            stop_process(sentinel)
            # A failed assertion must not leave the deliberately long-running fixture behind.
            marker = metadata / "leader.pid"
            if marker.exists():
                with contextlib.suppress(ValueError, ProcessLookupError):
                    pid = int(marker.read_text())
                    if pid > 1 and os.getpgid(pid) == pid:
                        os.killpg(pid, signal.SIGKILL)
            if process and process.stdout:
                process.stdout.close()
            fixture.shutdown()
            fixture.server_close()
            thread.join(timeout=5)


def check(app):
    server = app / "Contents/MacOS/smok-server"
    require(server.is_file(), "Build the desktop bundle before checking its lifecycle.")
    digest = hashlib.sha256(server.read_bytes()).hexdigest()
    cases = [check_case(server, mode) for mode in ("parent_death", "sigterm")]
    require(
        hashlib.sha256(server.read_bytes()).hexdigest() == digest,
        "Bundled sidecar changed during the lifecycle checks; rerun on the final build.",
    )
    return {
        "smok_version": __version__,
        "passed": True,
        "server_sha256": digest,
        "external_inference_requests": 0,
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app", type=Path, default=ROOT / "desktop/src-tauri/target/release/bundle/macos/Smok.app"
    )
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        output = json.dumps(check(args.app.resolve()), indent=2) + "\n"
        if args.report:
            args.report.write_text(output)
        print(output, end="")
        return 0
    except CheckFailed as exc:
        print(f"Desktop lifecycle check failed: {exc}")
    except (OSError, ValueError, KeyError, httpx.HTTPError, subprocess.SubprocessError) as exc:
        # Never echo launch URLs/tokens, request bodies, or captured sidecar output.
        print(f"Desktop lifecycle check failed ({type(exc).__name__}).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
