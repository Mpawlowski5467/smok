"""Explicit, project-owned Python environments for host command execution."""

import asyncio
import hashlib
import os
import shutil
from pathlib import Path

from smok.process import capture
from smok.settings import ProjectSettings
from smok.state import state_path, write_json


def _validated(root):
    directory = Path(root).resolve() / ".venv"
    configuration = directory / "pyvenv.cfg"
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(
            "The project .venv must be a real directory. Create or select it in Setup."
        )
    if configuration.is_symlink() or not configuration.is_file():
        raise ValueError("Existing .venv is not a Python environment; its files were preserved.")
    if configuration.stat().st_size > 8192:
        raise ValueError("The project pyvenv.cfg is too large to validate.")
    raw = configuration.read_bytes()
    values = {}
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeError as exc:
        raise ValueError("The project pyvenv.cfg is not valid UTF-8.") from exc
    for line in lines:
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip().casefold()] = value.strip()
    if values.get("include-system-site-packages", "").casefold() != "false":
        raise ValueError(
            "Existing .venv includes global packages or lacks isolation settings. "
            "Its configuration was preserved; use an isolated environment."
        )
    if (directory / "bin").is_symlink():
        raise ValueError("The project .venv/bin must be a real directory.")
    executable = directory / "bin" / "python3"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("The selected .venv Python is missing or not executable; no fallback ran.")
    return directory, executable, raw


def status(root):
    root = Path(root).resolve()
    settings = ProjectSettings(root)
    directory = root / ".venv"
    result = {
        "selected": settings.python_environment == ".venv",
        "available": False,
        "environment": settings.python_environment,
        "path": str(directory),
        "interpreter": None,
        "can_create": not directory.exists() and not directory.is_symlink(),
        "detail": "System Python is selected. Project Python is enabled only on request.",
    }
    if result["can_create"]:
        if result["selected"]:
            result["detail"] = "Selected project .venv is missing; commands will not fall back."
        return result
    try:
        _, executable, _ = _validated(root)
    except ValueError as exc:
        result["detail"] = str(exc)
    except OSError:
        result["detail"] = "Project Python could not be inspected; check folder permissions."
    else:
        result.update(
            available=True,
            interpreter=str(executable),
            detail="Project .venv is selected for host commands."
            if result["selected"]
            else "An isolated .venv is available; system Python remains selected.",
        )
    return result


def _select(root, value):
    # Preserve unrelated settings and approvals; do not rewrite the whole settings object.
    settings = ProjectSettings(root)
    settings.data["python_environment"] = value
    write_json(state_path(settings.root, "settings.json"), settings.data)
    return status(root)


def _prepare_creation(root):
    directory = root / ".venv"
    if not directory.exists() and not directory.is_symlink():
        executable = shutil.which("python3")
        if not executable:
            raise ValueError("Install Python 3 on PATH before creating a project environment.")
        # Exclusive mkdir prevents concurrent requests from overwriting a pre-existing folder.
        directory.mkdir()
        return executable
    return None


async def enable(root):
    """Create only a new .venv, or select an existing isolated one; never download packages."""
    root = await asyncio.to_thread(Path(root).resolve)
    executable = await asyncio.to_thread(_prepare_creation, root)
    if executable:
        environment = dict(os.environ)
        for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            environment.pop(key, None)
        result = await capture(
            [executable, "-I", "-S", "-m", "venv", ".venv"],
            root,
            seconds=30,
            limit=4000,
            env=environment,
        )
        if result.timed_out or result.code:
            reason = "timed out after 30s" if result.timed_out else "failed"
            raise ValueError(
                f"Project Python creation {reason}. Existing settings are unchanged; "
                "partial .venv files were preserved for inspection. "
                + result.output.decode(errors="replace")[-2000:]
            )
    await asyncio.to_thread(_validated, root)
    return await asyncio.to_thread(_select, root, ".venv")


def disable(root):
    """Return to inherited host command settings without deleting the environment."""
    return _select(root, None)


def inherit_runtime(target, source):
    """Disposable copies/workers intentionally use the originating project's dependencies."""
    target.python_environment = source.python_environment
    target.python_environment_root = getattr(source, "python_environment_root", source.root)


def runtime_context(settings):
    """Bounded public metadata for approval scope and command evidence, not dependency proof."""
    if settings.sandbox.backend != "host" or settings.python_environment is None:
        return None
    root = getattr(settings, "python_environment_root", settings.root)
    directory, executable, raw = _validated(root)
    resolved = executable.resolve(strict=True)
    info = resolved.stat()
    return {
        "path": str(directory),
        "interpreter": str(executable),
        "configuration_sha256": hashlib.sha256(raw).hexdigest(),
        "binary": [str(resolved), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns],
        "global_python_search_paths": False,
    }


def command_environment(settings):
    """None preserves the original environment; explicit isolation affects only this child."""
    context = runtime_context(settings)
    if context is None:
        return None
    environment = dict(os.environ)
    environment["PATH"] = (
        str(Path(context["path"]) / "bin") + os.pathsep + environment.get("PATH", os.defpath)
    )
    environment["VIRTUAL_ENV"] = context["path"]
    environment.pop("PYTHONHOME", None)
    environment.pop("PYTHONPATH", None)
    return environment
