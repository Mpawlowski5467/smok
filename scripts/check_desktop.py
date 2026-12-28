"""Check a locally built macOS app in a disposable workspace, with no model generation."""

import argparse
import hashlib
import json
import os
import plistlib
import re
import selectors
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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(app):
    server = app / "Contents/MacOS/smok-server"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    require(
        info["CFBundleShortVersionString"] == __version__, "Bundle version does not match Smok."
    )
    version = subprocess.run(
        [str(server), "--version"], capture_output=True, text=True, check=True, timeout=30
    ).stdout.strip()
    require(version == f"smok-gui {__version__}", "Bundled server version differs.")
    subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", str(app)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    checks = ["bundle version", "bundled server version", "complete bundle signature"]
    for name in ("LICENSE", "NOTICE"):
        require(
            (app / "Contents/Resources" / name).read_bytes() == (ROOT / name).read_bytes(),
            "Bundled source license or notice differs.",
        )
    checks.append("source license and notice byte parity")
    with tempfile.TemporaryDirectory(prefix="smok-native-check-") as temporary:
        workspace = Path(temporary).resolve()
        with (workspace / "server-stderr.log").open("w+") as stderr:
            process = subprocess.Popen(
                [
                    str(server),
                    "--workspace",
                    str(workspace),
                    "--model",
                    "local/setup-smoke",
                    "--native",
                    "--port",
                    "0",
                ],
                stdout=subprocess.PIPE,
                stderr=stderr,
                text=True,
                env={**os.environ, "SMOK_PROJECTS_DATA": str(workspace / "project-registry")},
            )
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    require(selector.select(timeout=30), "Bundled server did not become ready.")
                launch = json.loads(process.stdout.readline(8192))
                url = urlsplit(launch["url"])
                require(
                    url.scheme == "http" and url.hostname == "127.0.0.1", "Invalid launch origin."
                )
                origin = f"{url.scheme}://{url.netloc}"
                token = parse_qs(url.fragment)["token"][0]
                with httpx.Client(
                    base_url=origin, headers={"origin": origin}, timeout=10, trust_env=False
                ) as client:
                    require(
                        client.get("/api/health").json() == {"ready": True}, "Health check failed."
                    )
                    require(client.get("/api/bootstrap").status_code == 401, "Missing auth guard.")
                    require(
                        client.post("/api/login", json={"token": token}).status_code == 200,
                        "Login failed.",
                    )
                    require(
                        client.get("/api/bootstrap").json()["workspace"] == str(workspace),
                        "Wrong workspace.",
                    )
                    checks.extend(["loopback readiness", "authentication", "workspace bootstrap"])
                    connections = client.get("/api/connections")
                    require(connections.status_code == 200, "Connection catalog unavailable.")
                    catalog = connections.json()
                    require(
                        {"openai", "anthropic", "gemini", "custom"}
                        <= {row["id"] for row in catalog["providers"]}
                        and catalog["runs"] == [],
                        "Bundled connection catalog is incomplete.",
                    )
                    checks.append("API connection catalog without native process or inference")
                    presets = {row["id"]: row for row in catalog["providers"]}
                    require(
                        presets["openai"]["native_provider"] == "codex"
                        and presets["anthropic"]["native_provider"] == "claude-code"
                        and "account" in presets["openrouter"]["auth_methods"]
                        and presets["gemini"]["console_url"]
                        == "https://aistudio.google.com/apikey",
                        "Bundled authorization routes are incomplete.",
                    )
                    local_auth = client.post(
                        "/api/connections/providers/local/authorize", json={"method": "account"}
                    )
                    require(
                        local_auth.status_code == 200
                        and local_auth.json()["kind"] == "local"
                        and not local_auth.json()["opened"]
                        and catalog["logins"] == [],
                        "Local setup unexpectedly started account authorization.",
                    )
                    require(
                        client.post(
                            "/api/connections/providers/openai/authorize",
                            json={"method": "api_key", "url": "https://example.invalid"},
                        ).status_code
                        == 422,
                        "Authorization accepted an arbitrary browser URL.",
                    )
                    checks.append("provider authorization metadata and guarded local setup")
                    response = client.post("/api/diagnostics", json={})
                    require(response.status_code == 200, "Setup diagnostics failed.")
                    report = response.json()
                    require(
                        report["smok_version"] == __version__ and report["ok"],
                        "Bundled local setup failed.",
                    )
                    require(
                        report["generation_requests"] == 0 and not report["probe_requested"],
                        "Unexpected model request.",
                    )
                    require(
                        client.get("/api/sessions").json() == [], "Setup checks created a session."
                    )
                    checks.append("offline setup diagnostics without a session")
                    html = client.get("/").text
                    assets = re.findall(r'(?:src|href)="(/assets/[^"?#]+)"', html)
                    require(any(a.endswith(".js") for a in assets), "Missing compiled interface.")
                    for asset in assets:
                        require(".." not in Path(asset).parts, "Unsafe asset path.")
                        response = client.get(asset)
                        require(
                            response.status_code == 200
                            and response.content
                            == (ROOT / "src/smok/gui/static" / asset.lstrip("/")).read_bytes(),
                            "Compiled asset bytes differ.",
                        )
                    checks.append("compiled asset byte parity")
                    for asset in (ROOT / "src/smok/gui/static/assets").iterdir():
                        if not asset.is_file():
                            continue
                        response = client.get(f"/assets/{asset.name}")
                        require(
                            response.status_code == 200 and response.content == asset.read_bytes(),
                            "A lazy-loaded interface asset differs from the source build.",
                        )
                    checks.append("all lazy-loaded model picker and interface assets byte parity")
                    view = client.post("/api/sessions", json={}).json()
                    session = view["id"]
                    path = f"/api/sessions/{session}"
                    require(
                        client.patch(path, json={"turn_timeout": 0}).status_code == 422,
                        "Invalid deadline accepted.",
                    )
                    require(
                        client.patch(path, json={"turn_timeout": 90}).json()["limits"][
                            "turn_timeout"
                        ]
                        == 90,
                        "Deadline not saved.",
                    )
                    require(client.delete(path).status_code == 200, "Session release failed.")
                    view = client.post("/api/sessions", json={"resume": session}).json()
                    require(view["state"]["turn_timeout"] == 90, "Deadline not resumed.")
                    require(
                        client.patch(path, json={"turn_timeout": None}).json()["limits"][
                            "turn_timeout"
                        ]
                        is None,
                        "Deadline not cleared.",
                    )
                    require(view["state"]["turns"] == 0, "Unexpected generation.")
                    checks.append("deadline validation, save, resume, and clear")
                    board = client.get("/api/workbench").json()
                    task = client.post(
                        "/api/workbench",
                        json={
                            "operation": "create_task",
                            "revision": board["revision"],
                            "data": {"title": "Packaged workbench fixture"},
                        },
                    )
                    require(task.status_code == 200, "Packaged workbench task could not save.")
                    handoff = client.post(
                        "/api/workbench/handoff",
                        json={
                            "session_id": session,
                            "purpose": "consultation",
                            "example": "Synthetic fixture only",
                            "paths": [],
                        },
                    )
                    require(handoff.status_code == 200, "Packaged packet preview failed.")
                    require(not handoff.json()["external_calls"], "Packet preview made a call.")
                    started = client.post(
                        "/api/workbench/run",
                        json={
                            "session_id": session,
                            "kind": "failure",
                            "data": {"scenario": "failed_command"},
                        },
                    )
                    require(started.status_code == 202, "Packaged failure rehearsal failed.")
                    run_id = started.json()["id"]
                    deadline = time.monotonic() + 30
                    result = started.json()
                    while time.monotonic() < deadline:
                        result = client.get(f"/api/workbench/runs/{run_id}").json()
                        for approval in result.get("pending", []):
                            require(
                                client.post(
                                    path + "/approvals",
                                    json={
                                        "request_id": approval["request_id"],
                                        "decision": "allow",
                                    },
                                ).status_code
                                == 200,
                                "Packaged lab approval failed.",
                            )
                        if result["status"] not in {"running", "starting"}:
                            break
                        time.sleep(0.05)
                    require(result["status"] == "measured", "Packaged failure was not measured.")
                    require(result["result"]["status"] == "passed", "Failure was not observed.")
                    require(client.get(path).json()["state"]["turns"] == 0, "Unexpected inference.")
                    checks.extend(
                        [
                            "durable workbench task and reviewed packet without inference",
                            "packaged failure rehearsal, approval and isolated command evidence",
                        ]
                    )
                    if os.environ.get("SMOK_TEST_BROWSER") == "1":

                        class BrowserFixture(BaseHTTPRequestHandler):
                            def log_message(self, *_args):
                                pass

                            def do_GET(self):  # noqa: N802
                                raw = b'<button id="ready">Packaged browser ready</button>'
                                self.send_response(200)
                                self.send_header("Content-Type", "text/html")
                                self.send_header("Content-Length", str(len(raw)))
                                self.end_headers()
                                self.wfile.write(raw)

                        fixture = ThreadingHTTPServer(("127.0.0.1", 0), BrowserFixture)
                        thread = threading.Thread(target=fixture.serve_forever, daemon=True)
                        thread.start()
                        try:
                            started = client.post(
                                "/api/workbench/run",
                                json={
                                    "session_id": session,
                                    "kind": "browser",
                                    "data": {
                                        "url": f"http://127.0.0.1:{fixture.server_port}/",
                                        "actions": [
                                            {
                                                "action": "expect_text",
                                                "selector": "#ready",
                                                "value": "Packaged browser ready",
                                            }
                                        ],
                                    },
                                },
                            )
                            require(started.status_code == 202, "Packaged browser did not start.")
                            run_id = started.json()["id"]
                            deadline = time.monotonic() + 45
                            while time.monotonic() < deadline:
                                result = client.get(f"/api/workbench/runs/{run_id}").json()
                                for approval in result.get("pending", []):
                                    client.post(
                                        path + "/approvals",
                                        json={
                                            "request_id": approval["request_id"],
                                            "decision": "allow",
                                        },
                                    ).raise_for_status()
                                if result["status"] not in {"running", "starting"}:
                                    break
                                time.sleep(0.05)
                            require(result["status"] == "measured", "Packaged browser failed.")
                            evidence = result["result"]
                            require(evidence["status"] == "passed", "Packaged journey failed.")
                            require(bool(evidence["runs"][0]["screenshot"]), "Missing screenshot.")
                            require(
                                any(
                                    e["selector"] == "#ready"
                                    for e in evidence["runs"][0]["elements"]
                                ),
                                "Missing element evidence.",
                            )
                            checks.append("packaged Chromium journey, screenshot and element map")
                        finally:
                            fixture.shutdown()
                            fixture.server_close()
                            thread.join(timeout=5)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise
                process.stdout.close()
            require(process.returncode in {0, -15}, "Bundled server shutdown failed.")
            stderr.seek(0)
            errors = stderr.read()
            require(
                "Traceback" not in errors and "ERROR" not in errors,
                "Bundled server logged an error.",
            )
        with socket.socket() as connection:
            require(
                connection.connect_ex(("127.0.0.1", url.port)) != 0, "Listener survived shutdown."
            )
        journal = Journal(workspace, resume=session)
        try:
            require(
                journal.loaded["turn_timeout"] is None and journal.loaded["turns"] == 0,
                "Saved state differs after shutdown.",
            )
        finally:
            journal.close()
        checks.extend(["graceful shutdown", "listener closed", "session writer lock released"])
    return {
        "smok_version": __version__,
        "passed": True,
        "generation_requests": 0,
        "checks": checks,
        "executables": {
            name: hashlib.sha256((app / "Contents/MacOS" / name).read_bytes()).hexdigest()
            for name in ("smok-server", "smok-desktop")
        },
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
    except (OSError, ValueError, KeyError, httpx.HTTPError, subprocess.SubprocessError) as exc:
        # Do not expose launch tokens, configured values, or captured server output.
        print(
            f"Desktop check failed ({type(exc).__name__}). Check the local build and prerequisites."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
