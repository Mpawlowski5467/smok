"""Exercise packaged repository scans and chat across repeated long-source edits."""

import argparse
import hashlib
import json
import os
import selectors
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from check_desktop_lifecycle import CheckFailed, require, stop_process, wait_until

from smok import __version__

ROOT = Path(__file__).resolve().parents[1]


class Fixture(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), FixtureHandler)
        self.requests = 0
        self.valid_outlines = 0
        self.expected_line = 301


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/v1/chat/completions" or not 0 < length <= 1_000_000:
            self.send_error(400)
            return
        payload = json.loads(self.rfile.read(length))
        self.server.requests += 1
        # The outline is sent after the conversation, not in the system prompt, so a
        # changed outline does not invalidate the cached prompt prefix.
        request = json.dumps(payload["messages"], ensure_ascii=False)
        valid = (
            not self.headers.get("Authorization")
            and payload.get("model") == "fixture"
            and "Repository outline (Python/JS/TS" in request
            and f"{self.server.expected_line}: function mapped_function_0" in request
        )
        if not valid:
            self.send_error(400)
            return
        self.server.valid_outlines += 1
        chunks = [
            {"choices": [{"index": 0, "delta": {"content": "Repository map received."}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 5}},
        ]
        raw = (
            "".join("data: " + json.dumps(row) + "\n\n" for row in chunks) + "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def source_files(workspace, padding):
    for suffix, comment, definition in (
        ("py", "# padding\n", "def mapped_function_{i}():\n    return {i}\n"),
        ("js", "// padding\n", "function mapped_function_{i}() {{\n  return {i}; }}\n"),
        ("ts", "// padding\n", "function mapped_function_{i}(): number {{\n  return {i}; }}\n"),
    ):
        for number in range(12):
            (workspace / f"source_{number:02}.{suffix}").write_text(
                comment * padding + "".join(definition.format(i=i) for i in range(300))
            )


def check(server):
    require(server.is_file(), "Build the desktop sidecar before checking its functionality.")
    digest = hashlib.sha256(server.read_bytes()).hexdigest()
    process = None
    fixture = Fixture()
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="smok-packaged-functionality-") as temporary:
            workspace = Path(temporary).resolve()
            metadata = workspace / ".smok"
            metadata.mkdir(mode=0o700)
            source_files(workspace, 300)
            config = metadata / "fixture.json"
            config.write_text(
                json.dumps(
                    {
                        "providers": {
                            "scan": {
                                "adapter": "openai_compat",
                                "base_url": f"http://127.0.0.1:{fixture.server_port}/v1",
                                "api_key_env": "SMOK_FUNCTIONALITY_UNUSED_KEY",
                                "local": True,
                                "repo_map_tokens": 3000,
                                "max_output_tokens": 128,
                            }
                        }
                    }
                )
            )
            rg = shutil.which("rg")
            require(rg is not None, "Repository scanning requires ripgrep.")
            environment = {
                "PATH": os.defpath + os.pathsep + str(Path(rg).parent),
                "LANG": "en_US.UTF-8",
                "SMOK_PROJECTS_DATA": str(metadata / "project-registry"),
            }
            with (metadata / "stderr.log").open("w+") as stderr:
                process = subprocess.Popen(
                    [
                        str(server),
                        "--workspace",
                        str(workspace),
                        "--config",
                        str(config),
                        "--model",
                        "scan/fixture",
                        "--native",
                        "--port",
                        "0",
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
                require(url.scheme == "http" and url.hostname == "127.0.0.1", "Invalid origin.")
                origin = f"http://{url.netloc}"
                with httpx.Client(
                    base_url=origin, headers={"origin": origin}, timeout=10, trust_env=False
                ) as client:
                    require(
                        client.post(
                            "/api/login", json={"token": parse_qs(url.fragment)["token"][0]}
                        ).status_code
                        == 200,
                        "Sidecar login failed.",
                    )
                    response = client.post("/api/sessions", json={})
                    require(response.status_code == 200, "Session creation failed.")
                    path = f"/api/sessions/{response.json()['id']}"
                    for attempt in range(6):
                        # Reparse row references above CPython's small-int cache.
                        source_files(workspace, 300 + attempt)
                        fixture.expected_line = 301 + attempt
                        require(
                            client.post(
                                path + "/actions",
                                json={
                                    "action": "prompt",
                                    "data": {
                                        "prompt": "Explain this repository and mapped_function_0."
                                    },
                                },
                            ).status_code
                            == 202,
                            "Repository scan turn did not start.",
                        )

                        def finished():
                            require(
                                process.poll() is None,
                                "Sidecar crashed during repository scanning.",
                            )
                            view = client.get(path).json()
                            return view if not view["busy"] else None

                        view = wait_until(finished, "Repository scan turn timed out.", seconds=30)
                        require(view["state"]["turns"] == attempt + 1, "Turn did not complete.")
                        receipt = client.get(path + "/verification").json()
                        failure = next(
                            (
                                str(event["data"].get("message", ""))[:300]
                                for event in reversed(view.get("events", []))
                                if event.get("type") == "error"
                            ),
                            "",
                        )
                        require(
                            receipt["completion"] == "complete",
                            f"Chat returned an error. {failure}".strip(),
                        )
                        require(
                            fixture.valid_outlines == attempt + 1,
                            "Model did not receive the current outline.",
                        )
                    require(
                        client.get("/api/health").json() == {"ready": True},
                        "Server became unhealthy.",
                    )
                stop_process(process)
                require(process.returncode in {0, -15}, "Sidecar shutdown was abnormal.")
                stderr.seek(0)
                errors = stderr.read()
                require(
                    "Traceback" not in errors and "ERROR" not in errors, "Sidecar logged an error."
                )
    finally:
        stop_process(process)
        if process and process.stdout:
            process.stdout.close()
        fixture.shutdown()
        fixture.server_close()
        thread.join(timeout=5)
    require(
        hashlib.sha256(server.read_bytes()).hexdigest() == digest, "Sidecar changed during checks."
    )
    return {
        "smok_version": __version__,
        "passed": True,
        "server_sha256": digest,
        "fixture_requests": fixture.requests,
        "external_inference_requests": 0,
        "checks": [
            "36 long Python/JavaScript/TypeScript files",
            "6 real packaged chat turns",
            "line references above 256",
            "cache invalidation after edits",
            "current outlines in every request",
            "server healthy after repeated scans",
            "clean shutdown without logged errors",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--server",
        type=Path,
        default=ROOT
        / "desktop/src-tauri/target/release/bundle/macos/Smok.app/Contents/MacOS/smok-server",
    )
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        output = json.dumps(check(args.server.resolve()), indent=2) + "\n"
        if args.report:
            args.report.write_text(output)
        print(output, end="")
        return 0
    except CheckFailed as exc:
        print(f"Desktop functionality check failed: {exc}")
    except (OSError, ValueError, KeyError, httpx.HTTPError, subprocess.SubprocessError) as exc:
        print(f"Desktop functionality check failed ({type(exc).__name__}).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
