"""Read-only setup checks. Model discovery is explicit and never generates tokens."""

import ast
import asyncio
import math
import os
import re
import secrets
import shutil
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

import yaml

from smok import __version__
from smok.gui.config import Configuration
from smok.models.providers import DiscoveryError, discover_models
from smok.process import capture
from smok.secrets import child_environment
from smok.settings import ProjectSettings
from smok.state import state_path

PROBE_SECONDS = 5
MAX_DISCOVERY_BYTES = 256_000
SLOW_STARTUP_SECONDS = 0.5

# The child starts without site processing, then traces the real site phase.
# Only built-in/frozen modules are imported before installing the trace. Never
# echo arbitrary startup output: it can contain project or account information.
_STARTUP_TRACE = """
import _frozen_importlib_external
import os
import sys
import time
marker = TRACE_MARKER
original = os.listdir
events = 0
def listing(path=None):
    global events
    report = isinstance(path, str) and len(path) <= 2000 and events < 64
    if report:
        events += 1
        print(marker + repr(('start', path)), flush=True)
    began = time.monotonic()
    try:
        return original(path)
    finally:
        if report:
            print(marker + repr(('end', path, time.monotonic() - began)), flush=True)
os.listdir = listing
_frozen_importlib_external._os.listdir = listing
import site
site.main()
print(marker + repr(('complete',)), flush=True)
"""


def item(identifier, label, status, detail, remedy=""):
    return dict(id=identifier, label=label, status=status, detail=detail, remedy=remedy)


def frontend_check():
    try:
        root = files("smok.gui").joinpath("static")
        html = root.joinpath("index.html").read_text()
        assets = re.findall(r'(?:src|href)="(/assets/[^"?#]+)"', html)
        if not any(path.endswith(".js") for path in assets) or any(
            ".." in Path(path).parts or not root.joinpath(path.lstrip("/")).is_file()
            for path in assets
        ):
            raise ValueError("Missing compiled assets")
        return item(
            "frontend", "Desktop and browser interface", "ok", "Compiled assets are present."
        )
    except (OSError, ValueError):
        return item(
            "frontend",
            "Desktop and browser interface",
            "warning",
            "Compiled assets are missing.",
            "Reinstall the wheel or run npm --prefix web run build from a source checkout. "
            "CLI use is unaffected.",
        )


def python_environment_check(root):
    from smok.python_runtime import status

    environment = status(root)
    return item(
        "python_environment",
        "Project Python environment",
        "error" if environment["selected"] and not environment["available"] else "ok",
        environment["detail"],
        "Open Setup to create or select a project Python environment."
        if not environment["selected"]
        else "Check the selected project environment in Setup."
        if not environment["available"]
        else "",
    )


def local_checks(root, *, model=None, config_path=None, base_url=None):
    """Return public checks plus private probe inputs; do not create metadata or load keys."""
    root = Path(root).resolve()
    checks = [
        item(
            "python",
            "Python runtime",
            "ok" if sys.version_info >= (3, 12) else "error",
            f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "Use Python 3.12 or later." if sys.version_info < (3, 12) else "",
        )
    ]
    for name, label in (("git", "Git"), ("rg", "Ripgrep")):
        present = bool(shutil.which(name))
        checks.append(
            item(
                name,
                label,
                "ok" if present else "error",
                "Executable is on PATH." if present else "Executable is missing from PATH.",
                "Install " + label + " and restart Smok." if not present else "",
            )
        )
    checks.append(frontend_check())
    config, key = None, None
    if not root.is_dir():
        checks.append(
            item(
                "workspace",
                "Workspace",
                "error",
                "The workspace is not a directory.",
                "Choose an existing project folder with -C or the native workspace picker.",
            )
        )
        return checks, config, key
    try:
        metadata = state_path(root)
        if metadata.exists() and not metadata.is_dir():
            raise ValueError("Metadata is not a directory")
        target = metadata if metadata.exists() else root
        writable = os.access(target, os.W_OK | os.X_OK)
        checks.append(
            item(
                "workspace",
                "Workspace",
                "ok" if writable else "error",
                "Permissions allow project metadata; no write was attempted."
                if writable
                else "Project metadata is not writable by this process.",
                "Choose a writable folder or correct its permissions." if not writable else "",
            )
        )
        # Bound settings reads before using the ordinary settings validator.
        settings_path = state_path(root, "settings.json")
        if settings_path.exists() and settings_path.stat().st_size > 128_000:
            raise ValueError("Settings exceed 128 KB")
        settings = ProjectSettings(root)
        checks.append(python_environment_check(root))
        checks.append(
            item(
                "settings",
                "Project settings",
                "ok",
                f"Permissions: {settings.permission_mode}. "
                f"Shell backend: {settings.sandbox.backend}.",
            )
        )
        if settings.sandbox.backend == "docker":
            checks.append(
                item(
                    "docker",
                    "Docker shell",
                    "warning" if shutil.which("docker") else "error",
                    "Daemon and image availability have not been checked.",
                    "Start Docker and ensure the configured image is installed before shell use.",
                )
            )
    except (OSError, ValueError):
        checks.append(
            item(
                "settings",
                "Project settings",
                "error",
                "Could not read safe, valid project settings.",
                "Check .smok/settings.json and ensure .smok and its files are not symlinks.",
            )
        )
        return checks, config, key
    try:
        configuration = Configuration(
            root, model=model, config_path=config_path, base_url=base_url, load_keys=False
        )
        config = configuration.resolve()
        keys = configuration.saved_keys()
        configuration.validate_keys(keys)
        key = keys.get(config.api_key_env, os.getenv(config.api_key_env))
        if configuration.has_explicit_default():
            checks.append(item("model", "Model profile", "ok", config.name))
        else:
            checks.append(
                item(
                    "model",
                    "Model profile",
                    "ok",
                    "No model is selected. Smok picks an installed Ollama model when it starts.",
                    "Check the model connection (--probe-model) to see which one, "
                    "or choose a model.",
                )
            )
            return checks, None, None
        missing = config.key_required and not key
        checks.append(
            item(
                "credentials",
                "Account sign-in" if config.adapter == "native_cli" else "API credentials",
                "error" if missing else "ok",
                "The official CLI manages this subscription. "
                "Use Check model connection to verify sign-in."
                if config.adapter == "native_cli"
                else "The selected profile requires a key that is not configured."
                if missing
                else "A key is configured."
                if key
                else "This profile does not require a key.",
                "Add the key in Settings → API keys or set the profile's key environment variable."
                if missing
                else "",
            )
        )
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        # Parser/HTTP exception text can include user secrets. Do not reflect it.
        config, key = None, None
        checks.append(
            item(
                "model",
                "Model profile",
                "error",
                "Could not read a valid model profile or key file.",
                "Check --model, --config, endpoint settings, and .smok/gui.json / gui-keys.json.",
            )
        )
    return checks, config, key


async def probe_model(config, key, *, transport=None):
    if config.adapter == "native_cli":
        from smok.models.base import ModelError
        from smok.models.native_cli import NativeCLIAdapter

        try:
            with tempfile.TemporaryDirectory(prefix="smok-account-check-") as directory:
                async with asyncio.timeout(PROBE_SECONDS):
                    await NativeCLIAdapter(config)._preflight(Path(directory))
            return item(
                "connection",
                "Model connection",
                "ok",
                "The official CLI is installed and signed in with a subscription. "
                "Model access, generation, and tool support have not been tested.",
            )
        except (ModelError, OSError, RuntimeError, TimeoutError, ValueError):
            return item(
                "connection",
                "Model connection",
                "error",
                "Could not verify a supported CLI and signed-in subscription account.",
                "Open Connections to check sign-in or update the official CLI. "
                "No generation was sent.",
            )
    try:
        # Keep this outer deadline configurable for diagnostics and its callers.
        async with asyncio.timeout(PROBE_SECONDS):
            catalog = await discover_models(
                config, key, transport=transport, max_bytes=MAX_DISCOVERY_BYTES
            )
        if config.model not in {m["id"] for m in catalog["models"]}:
            return item(
                "connection",
                "Model connection",
                "error" if config.local else "warning",
                "The endpoint responded, but the selected model was not listed.",
                "Choose an available model in Settings. Hosted catalogs may be incomplete.",
            )
        return item(
            "connection",
            "Model connection",
            "ok",
            "The endpoint lists the selected model. "
            "Generation and tool support have not been tested.",
        )
    except DiscoveryError as exc:
        return item(
            "connection",
            "Model connection",
            "skipped"
            if exc.kind == "credentials"
            else "warning"
            if exc.kind == "unsupported"
            else "error",
            str(exc),
            "Check the endpoint and API credentials in Settings. "
            "No model was downloaded or prompted; generation remains unverified.",
        )
    except TimeoutError:
        return item(
            "connection",
            "Model connection",
            "error",
            "Could not obtain a valid model list within the bounded connection check.",
            "Start the model server and check its endpoint. No model was downloaded or prompted.",
        )


def _startup_trace_detail(result, marker):
    """Extract only our bounded path/timing records, never arbitrary child output."""
    pending = []
    slowest = None
    complete = False
    for line in result.output.decode("utf-8", errors="replace").splitlines():
        if not line.startswith(marker) or len(line) > 5000:
            continue
        try:
            value = ast.literal_eval(line[len(marker) :])
        except (ValueError, SyntaxError, RecursionError):
            continue
        if not isinstance(value, tuple) or not value:
            continue
        if value == ("complete",):
            complete = True
        elif len(value) in {2, 3} and isinstance(value[1], str) and len(value[1]) <= 2000:
            path = value[1]
            if value[0] == "start" and len(value) == 2:
                pending.append(path)
            elif (
                value[0] == "end"
                and len(value) == 3
                and type(value[2]) in {int, float}
                and 0 <= value[2] <= 30
                and math.isfinite(value[2])
            ):
                if path not in pending:
                    continue
                pending.remove(path)
                if slowest is None or value[2] > slowest[1]:
                    slowest = (path, value[2])
    if result.timed_out and pending and not result.truncated:
        return (
            f" The follow-up startup trace was still listing {pending[-1]!r} "
            "when its 5s deadline ended."
        )
    if slowest and slowest[1] >= SLOW_STARTUP_SECONDS:
        return (
            f" The follow-up startup trace spent {slowest[1]:.2f}s listing "
            f"{slowest[0]!r}. This identifies a slow startup path; "
            "it does not establish why the operating system delayed access."
        )
    if complete and not result.timed_out:
        return " The follow-up startup trace did not reproduce a slow directory access."
    if result.truncated:
        return (
            " The startup trace reached its output limit, so directory attribution is incomplete."
        )
    return " The bounded follow-up startup trace could not identify a slow directory."


async def command_runtime_check(root):
    """Explicit startup check; at most 5s normal startup plus a 5s site trace."""
    from smok.python_runtime import command_environment

    try:
        environment = command_environment(ProjectSettings(root))
        executable = (
            shutil.which("python3", path=environment["PATH"])
            if environment is not None
            else shutil.which("python3")
        )
    except (OSError, ValueError):
        return item(
            "command_runtime",
            "Python command startup",
            "error",
            "The selected project Python environment could not be used.",
            "Check the project Python environment in Setup.",
        )
    if not executable:
        return item(
            "command_runtime",
            "Python command startup",
            "warning",
            "python3 is unavailable on the app's PATH.",
            "Install Python or use an absolute interpreter path in commands.",
        )
    try:
        # The interpreter runs its environment's startup hooks (.pth files,
        # sitecustomize), which are project code: no provider credentials.
        options = {"env": child_environment(environment)}
        result = await capture(
            [executable, "-c", "print('smok-runtime-ready', flush=True)"],
            root,
            seconds=5,
            limit=2000,
            **options,
        )
    except OSError:
        return item(
            "command_runtime",
            "Python command startup",
            "error",
            "The selected Python executable could not start.",
            "Check the interpreter installation and folder permissions.",
        )
    passed = not result.timed_out and result.code == 0 and b"smok-runtime-ready" in result.output
    slow = result.elapsed_seconds >= SLOW_STARTUP_SECONDS
    trace_detail = ""
    if slow or not passed:
        marker = f"smok-startup-{secrets.token_hex(8)}:"
        try:
            trace = await capture(
                [executable, "-S", "-c", _STARTUP_TRACE.replace("TRACE_MARKER", repr(marker))],
                root,
                seconds=5,
                limit=16_000,
                **options,
            )
            trace_detail = _startup_trace_detail(trace, marker)
        except OSError:
            trace_detail = " The follow-up startup trace could not start."
    return item(
        "command_runtime",
        "Python command startup",
        "ok" if passed and not slow else "warning",
        f"{executable} in {root}: "
        + (
            f"started and printed a marker in {result.elapsed_seconds:.2f}s."
            if passed
            else "did not finish the startup probe within 5s."
            if result.timed_out
            else f"startup probe exited with code {result.code}."
        )
        + trace_detail,
        "This checks host interpreter startup only; it does not run your project or change "
        "command timeouts. A project Python environment avoids unrelated global startup "
        "packages. Create or select one in Setup, then run this check again."
        if slow or not passed
        else "The selected host interpreter completed the bounded startup check.",
    )


async def diagnose(
    root,
    *,
    model=None,
    config_path=None,
    base_url=None,
    probe=False,
    choose=False,
    transport=None,
    runtime=False,
):
    root = await asyncio.to_thread(Path(root).resolve)
    options = {"config_path": config_path, "base_url": base_url}
    checks, config, key = await asyncio.to_thread(local_checks, root, model=model, **options)
    unselected = None
    undecided = config is None and any(c["id"] == "model" and c["status"] == "ok" for c in checks)
    if choose and undecided:
        from smok.gui.model_catalog import choose_installed_model

        selection = await choose_installed_model(
            Configuration(root, load_keys=False, **options), transport=transport
        )
        if selection and selection["selector"]:
            checks, config, key = await asyncio.to_thread(
                local_checks, root, model=selection["selector"], **options
            )
            for check in checks:
                if check["id"] == "model":
                    check["detail"] += f" ({selection['reason']})"
        elif selection:
            unselected = selection["reason"]
    connection = (
        (await probe_model(config, key, transport=transport))
        if probe and config
        else item("connection", "Model connection", "error", unselected)
        if unselected
        else item(
            "connection",
            "Model connection",
            "skipped",
            "Connection was not checked. No network request was sent.",
            "Use Check model connection or --doctor --probe-model to request a model list.",
        )
    )
    checks.append(connection)
    if runtime:
        checks.append(await command_runtime_check(root))
    return {
        "schema_version": 1,
        "smok_version": __version__,
        "workspace": str(root),
        "model": config.name if config else None,
        "ok": not any(c["status"] == "error" for c in checks),
        "probe_requested": probe,
        "generation_requests": 0,
        "checks": checks,
    }
