import ast
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from smok.permissions import allow
from smok.settings import ProjectSettings
from smok.workbench.browser import export_test, origin, run_browser, validate


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "file:///etc/passwd",
        "http://127.0.0.1:1@evil.test",
        "http://localhost/?token=secret",
        "http://localhost:bad",
    ],
)
def test_browser_rejects_external_and_credential_urls(url):
    with pytest.raises(ValueError):
        validate({"url": url})


def test_browser_blocks_smok_port_on_every_loopback_alias():
    with pytest.raises(ValueError, match="Smok"):
        validate({"url": "http://localhost:4567/"}, ["http://127.0.0.1:4567/"])
    assert origin("http://[::1]:8080/") == ("http", "::1", 8080)


def test_browser_validates_actions_and_exports_escaped_test():
    actions = [
        {"action": "fill", "selector": "#name", "value": "hello\n'world"},
        {"action": "click", "selector": "#submit"},
        {"action": "expect_text", "selector": "#result", "value": "saved"},
    ]
    assert validate({"url": "http://127.0.0.1:8080", "actions": actions})[1] == actions
    source = export_test(actions)
    ast.parse(source)
    assert "to_contain_text('saved')" in source
    assert "BASE_URL" in source
    with pytest.raises(ValueError):
        validate(
            {"url": "http://127.0.0.1", "actions": [{"action": "evaluate", "selector": "body"}]}
        )


async def test_browser_denial_does_not_import_or_launch_playwright(tmp_path):
    settings = ProjectSettings(tmp_path, data={"permissions": "full-auto"})
    result = await run_browser(
        tmp_path, settings, {"url": "http://127.0.0.1:8080"}, None, permission_mode="ask"
    )
    assert result == {"kind": "browser", "status": "denied", "runs": []}


@pytest.mark.skipif(
    os.environ.get("SMOK_TEST_BROWSER") != "1", reason="Explicit local browser check"
)
@pytest.mark.parametrize("frozen", [False, True])
async def test_real_loopback_journey_comparison_blocks_subresources_and_redirects(
    tmp_path, monkeypatch, frozen
):
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    pytest.importorskip("playwright.async_api")
    external_requests = []
    original_cookies = []

    class Outside(BaseHTTPRequestHandler):
        def do_GET(self):
            external_requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"must never be requested")

        def log_message(self, *_args):
            pass

    outside = ThreadingHTTPServer(("127.0.0.1", 0), Outside)
    outside_url = f"http://127.0.0.1:{outside.server_port}"

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", outside_url + "/redirect-target")
                self.end_headers()
                return
            original_cookies.append((self.path, self.headers.get("Cookie")))
            number = "10" if self.path == "/before" else "11"
            content = (
                '<html><body><input id="name">'
                '<button id="go" data-source="example.tsx:7">Go</button>'
                '<input id="secret" type="password" value="must-not-map">'
                '<div id="result">Ready</div><img src="/redirect">'
                f'<img src="{outside_url}/direct">'
                '<script>console.error("fixture diagnostic"); '
                'document.querySelector("#go").onclick = () => {'
                'document.querySelector("#result").textContent = "Hello " + '
                f'document.querySelector("#name").value + " total {number}"'
                "};</script></body></html>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Set-Cookie", "fixture=private; SameSite=Lax")
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threads = [
        threading.Thread(target=item.serve_forever, daemon=True) for item in (server, outside)
    ]
    for thread in threads:
        thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        result = await run_browser(
            tmp_path,
            ProjectSettings(tmp_path),
            {
                "url": base + "/before",
                "compare_url": base + "/after",
                "actions": [
                    {"action": "fill", "selector": "#name", "value": "Ada"},
                    {"action": "click", "selector": "#go"},
                    {"action": "expect_text", "selector": "#result", "value": "Hello Ada"},
                ],
            },
            allow,
        )
        assert result["status"] == "passed"
        assert len(result["runs"]) == 2
        assert all(run["screenshot"].startswith("data:image/png;base64,") for run in result["runs"])
        assert all(run["blocked_requests"] for run in result["runs"])
        assert "total 10" in result["visible_text_diff"]
        assert "total 11" in result["visible_text_diff"]
        assert not external_requests
        for run in result["runs"]:
            button = next(element for element in run["elements"] if element["selector"] == "#go")
            assert button["tag"] == "button" and button["text"] == "Go"
            assert button["rect"]["width"] > 0 and button["rect"]["height"] > 0
            assert button["source_hint"] == {"value": "example.tsx:7", "verified": False}
            assert not any(element["selector"] == "#secret" for element in run["elements"])
            assert "must-not-map" not in str(run["elements"])
            assert "fixture diagnostic" in run["console_errors"]
        assert all(
            cookie is None for path, cookie in original_cookies if path in {"/before", "/after"}
        )
        ast.parse(result["test_source"])
    finally:
        for item in (server, outside):
            item.shutdown()
            item.server_close()
        for thread in threads:
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.skipif(
    os.environ.get("SMOK_TEST_BROWSER") != "1", reason="Explicit local browser check"
)
async def test_a_journey_waits_for_an_element_that_appears_a_moment_later(tmp_path):
    pytest.importorskip("playwright.async_api")

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            content = (
                b"<html><body><script>setTimeout(() => {"
                b"document.body.innerHTML = '<p id=late>Saved</p><i></i><i></i>'"
                b"}, 400);</script></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for selector, status in (("#late", "passed"), ("i", "failed")):
            result = await run_browser(
                tmp_path,
                ProjectSettings(tmp_path),
                {
                    "url": f"http://127.0.0.1:{server.server_port}/",
                    "actions": [{"action": "expect_text", "selector": selector, "value": "Saved"}],
                },
                allow,
            )
            assert result["status"] == status, result
    finally:
        server.shutdown()
        server.server_close()
