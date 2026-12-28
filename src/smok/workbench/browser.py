"""Explicit, bounded browser journeys against user-selected loopback origins."""

import asyncio
import base64
import contextlib
import difflib
import ipaddress
import json
import os
import re
import sys
from urllib.parse import urljoin, urlsplit

from smok.extensions.catalog import fingerprint
from smok.permissions import PermissionPolicy, Unanswered
from smok.tools.registry import PreparedTool
from smok.types import ToolCall, ToolSpec

MAX_ACTIONS = 20
MAX_SCREENSHOT = 750_000
ELEMENT_MAP = r"""() => {
  const unique = selector => {
    try { return document.querySelectorAll(selector).length === 1; } catch { return false; }
  };
  const selectorFor = element => {
    if (element.id) {
      const selector = '#' + CSS.escape(element.id);
      if (unique(selector)) return selector;
    }
    const testid = element.getAttribute('data-testid');
    if (testid) {
      const selector = '[data-testid="' + CSS.escape(testid) + '"]';
      if (unique(selector)) return selector;
    }
    let selector = '', node = element;
    for (let depth = 0; node && depth < 8; depth++, node = node.parentElement) {
      let part = node.localName;
      if (!part) break;
      const siblings = node.parentElement ? [...node.parentElement.children].filter(
        child => child.localName === node.localName) : [node];
      if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      selector = part + (selector ? ' > ' + selector : '');
      if (unique(selector)) return selector;
    }
    return null;
  };
  const candidates = [...document.querySelectorAll('body *')].slice(0, 10000).filter(el => {
    if (el.matches('script,style,link,meta,input[type="password"]')) return false;
    const rect = el.getBoundingClientRect(), style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && rect.right > 0 && rect.bottom > 0
      && rect.left < innerWidth && rect.top < innerHeight
      && style.visibility !== 'hidden' && style.display !== 'none';
  });
  candidates.sort((a, b) => Number(b.matches('button,a,input,select,textarea,[role]'))
    - Number(a.matches('button,a,input,select,textarea,[role]')));
  return candidates.slice(0, 150).map(el => {
    const rect = el.getBoundingClientRect();
    const hint = el.getAttribute('data-source') || el.getAttribute('data-file');
    return {selector: selectorFor(el), tag: el.localName,
      text: (el.matches('input,textarea,select') ? '' : el.innerText || '').slice(0, 200),
      rect: {x: rect.x, y: rect.y, width: rect.width, height: rect.height},
      source_hint: hint ? {value: hint.slice(0, 500), verified: false} : null};
  }).filter(el => el.selector && el.selector.length <= 500);
}"""


def origin(url):
    if not isinstance(url, str) or len(url) > 2000:
        raise ValueError("Choose a loopback HTTP URL of at most 2,000 characters.")
    try:
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        host = parsed.hostname or ""
    except ValueError as exc:
        raise ValueError("Choose a valid loopback URL and port.") from exc
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    if parsed.scheme not in {"http", "https"} or not local or parsed.username or parsed.password:
        raise ValueError("Browser lab accepts loopback HTTP(S) URLs without embedded credentials.")
    if parsed.query and re.search(r"(?i)(token|secret|password|api[_-]?key|auth)=", parsed.query):
        raise ValueError("Do not place credentials in browser lab URLs.")
    # All loopback aliases at a blocked port represent the same local service.
    return parsed.scheme, host.lower(), port


def validate(data, blocked_origins=()):
    if not isinstance(data, dict):
        raise ValueError("Browser experiment must be an object.")
    urls = [data.get("url")]
    if data.get("compare_url"):
        urls.append(data["compare_url"])
    blocked = {origin(item)[2] for item in blocked_origins}
    for url in urls:
        if origin(url)[2] in blocked:
            raise ValueError("The Smok application itself cannot be a browser-lab target.")
    actions = data.get("actions", [])
    if not isinstance(actions, list) or len(actions) > MAX_ACTIONS:
        raise ValueError("Browser journeys support at most 20 explicit actions.")
    for action in actions:
        if not isinstance(action, dict) or action.get("action") not in {
            "click",
            "fill",
            "press",
            "expect_text",
        }:
            raise ValueError("Use click, fill, press or expect_text browser actions.")
        selector = action.get("selector")
        if not isinstance(selector, str) or not 1 <= len(selector) <= 500:
            raise ValueError("Each browser action needs a selector of 1–500 characters.")
        key = "key" if action["action"] == "press" else "value"
        if action["action"] != "click" and (
            not isinstance(action.get(key), str) or len(action[key]) > 2000
        ):
            raise ValueError("Browser action values must be strings of at most 2,000 characters.")
    return urls, actions


def export_test(actions):
    """Export the exact reviewed journey; URLs are supplied at test runtime."""
    lines = [
        '"""Recorded Smok journey. Run with pytest-playwright and BASE_URL set."""',
        "import os",
        "from playwright.sync_api import expect",
        "",
        "def test_recorded_behavior(page):",
        '    page.goto(os.environ["BASE_URL"])',
    ]
    for action in actions:
        locator = f"page.locator({action['selector']!r})"
        match action["action"]:
            case "click":
                lines.append(f"    {locator}.click()")
            case "fill":
                lines.append(f"    {locator}.fill({action['value']!r})")
            case "press":
                lines.append(f"    {locator}.press({action['key']!r})")
            case "expect_text":
                lines.append(f"    expect({locator}).to_contain_text({action['value']!r})")
    return "\n".join(lines) + "\n"


async def _capture(browser, url, actions):
    expected_origin = origin(url)
    blocked = []
    requests = 0
    context = await browser.new_context(
        viewport={"width": 1280, "height": 720},
        service_workers="block",
        accept_downloads=False,
        permissions=[],
    )

    async def route(request):
        nonlocal requests
        requests += 1
        try:
            allowed = requests <= 200 and origin(request.request.url) == expected_origin
        except ValueError:
            allowed = False
        if allowed:
            # Intercept redirects before the browser follows them. Continuing a
            # routed request can otherwise let a redirect escape the first URL.
            try:
                response = await request.fetch(max_redirects=0, timeout=10000)
                location = response.headers.get("location")
                if location and origin(urljoin(request.request.url, location)) != expected_origin:
                    blocked.append("Redirect outside the approved origin")
                    await request.abort()
                elif int(response.headers.get("content-length", "0")) > 8_000_000:
                    blocked.append("Resource exceeds 8 MB")
                    await request.abort()
                else:
                    await request.fulfill(response=response)
            except Exception:
                blocked.append("Request could not complete inside the approved origin")
                await request.abort()
        else:
            parsed = urlsplit(request.request.url)
            blocked.append(f"{parsed.scheme}://{parsed.hostname}{parsed.path}"[:500])
            await request.abort()

    async def socket_route(socket):
        blocked.append("WebSocket blocked")
        await socket.close()

    await context.route("**/*", route)
    if not hasattr(context, "route_web_socket"):
        await context.close()
        raise ValueError("Upgrade Playwright to a version with route_web_socket support.")
    await context.route_web_socket("**/*", socket_route)
    page = await context.new_page()
    console_errors, page_errors = [], []
    page.on(
        "console",
        lambda message: (
            console_errors.append(message.text[:2000])
            if message.type == "error" and len(console_errors) < 30
            else None
        ),
    )
    page.on(
        "pageerror",
        lambda error: page_errors.append(str(error)[:2000]) if len(page_errors) < 30 else None,
    )
    page.set_default_timeout(5000)
    observations = []
    status, error = "passed", None
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=10000)
        if origin(page.url) != expected_origin:
            raise ValueError("Navigation left the approved loopback origin.")
        from playwright.async_api import TimeoutError as LateElement

        for index, action in enumerate(actions):
            locator = page.locator(action["selector"])
            # Counting does not wait for an element that is still to come.
            with contextlib.suppress(LateElement):
                await locator.first.wait_for(state="attached")
            if await locator.count() != 1:
                raise ValueError(f"Action {index + 1}: selector must match exactly one element.")
            if (
                action["action"] == "fill"
                and (await locator.get_attribute("type") or "").lower() == "password"
            ):
                raise ValueError("Password fields cannot be recorded or exported.")
            match action["action"]:
                case "click":
                    await locator.click()
                case "fill":
                    await locator.fill(action["value"])
                case "press":
                    await locator.press(action["key"])
                case "expect_text":
                    from playwright.async_api import expect

                    await expect(locator).to_contain_text(action["value"], timeout=5000)
            if origin(page.url) != expected_origin:
                raise ValueError("Action navigation left the approved loopback origin.")
            observations.append(
                {
                    "index": index,
                    "selector": action["selector"],
                    "action": action["action"],
                    "status": "passed",
                }
            )
    except asyncio.CancelledError:
        await context.close()
        raise
    except Exception as exc:
        status, error = "failed", str(exc)[:2000]
    try:
        try:
            elements = await page.evaluate(ELEMENT_MAP)
        except Exception:
            elements = []
        try:
            text = (await page.locator("body").inner_text(timeout=3000))[:16000]
        except Exception:
            text = ""
        # A viewport capture has a bounded pixel count; output is separately capped.
        try:
            png = await page.screenshot(type="png", full_page=False, timeout=5000)
        except Exception:
            png = b""
        screenshot = (
            "data:image/png;base64," + base64.b64encode(png).decode()
            if png and len(png) <= MAX_SCREENSHOT
            else None
        )
        return {
            "url": url,
            "status": status,
            "error": error,
            "actions": observations,
            "visible_text": text,
            "screenshot": screenshot,
            "screenshot_omitted": screenshot is None,
            "blocked_requests": blocked[:50],
            "elements": elements,
            "viewport": {"width": 1280, "height": 720},
            "console_errors": console_errors,
            "page_errors": page_errors,
        }
    finally:
        await context.close()


async def run_browser(root, settings, data, approver, *, permission_mode=None, blocked_origins=()):
    urls, actions = validate(data, blocked_origins)
    prepared = PreparedTool(
        ToolCall("workbench-browser", "workbench_browser", json.dumps(data)),
        ToolSpec(
            "workbench_browser",
            "Run an explicit loopback browser journey and capture visible content.",
            {"type": "object"},
            True,
        ),
        {"urls": urls, "actions": actions, "capture": "visible text and viewport screenshots"},
        requires_approval=True,
        workspace=str(root),
        approval_key=fingerprint(
            {
                "name": "workbench_browser",
                "urls": urls,
                "actions": actions,
                "boundary": "loopback-origin-v1",
                "blocked": list(blocked_origins),
            }
        ),
    )
    policy = PermissionPolicy(settings, permission_mode)
    allowed, decision = policy.allowed(prepared), None
    if not allowed and approver is not None:
        decision = await approver(prepared)
        allowed = decision in (True, "always")
        if decision == "always":
            policy.remember(prepared)
    if not allowed:
        status = "unanswered" if isinstance(decision, Unanswered) else "denied"
        return {"kind": "browser", "status": status, "runs": []}
    if getattr(sys, "frozen", False):
        # Playwright otherwise assumes Chromium was embedded beside its extracted
        # driver. Smok ships the driver and uses the separately installed normal
        # browser cache. An explicit user override still takes precedence.
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "")
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise ValueError(
            "Browser lab needs optional Playwright. Install it in Smok's Python environment "
            "with `uv pip install playwright`, then run `python -m playwright install chromium`."
        ) from exc
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch()
        except Exception as exc:
            raise ValueError(
                "Playwright Chromium could not start. Run `python -m playwright install chromium` "
                "in Smok's Python environment."
            ) from exc
        try:
            async with asyncio.timeout(120):
                runs = [await _capture(browser, url, actions) for url in urls]
        finally:
            await browser.close()
    diff = ""
    if len(runs) == 2:
        diff = "\n".join(
            difflib.unified_diff(
                runs[0]["visible_text"].splitlines(),
                runs[1]["visible_text"].splitlines(),
                fromfile="first",
                tofile="second",
            )
        )[:16000]
    return {
        "kind": "browser",
        "status": "passed" if all(run["status"] == "passed" for run in runs) else "failed",
        "runs": runs,
        "visible_text_diff": diff,
        "recording": actions,
        "test_source": export_test(actions),
        "limitation": "Fresh browser contexts share no user cookies. Only each selected loopback "
        "origin is allowed; external resources, WebSockets and service workers are blocked. "
        "This executes a reviewed sequence, not a passive recorder. Captured content may contain "
        "project data. Exported tests require human review and a separately started local app.",
    }
