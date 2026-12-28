"""Bounded, explicitly approved experiments in disposable workspace copies.

Copies prevent accidental edits by the lab itself. Approved host commands retain
the user's host permissions; use the existing Docker backend for shell isolation.
"""

import difflib
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from smok.checkpoints import EXCLUDED, Checkpoints, git_environment
from smok.permissions import PermissionPolicy, Unanswered
from smok.python_runtime import command_environment, inherit_runtime, runtime_context
from smok.secrets import secret_file
from smok.settings import ProjectSettings
from smok.state import state_path
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import ToolCall

MAX_FILES = 5000
# Hash-only observations can cover larger projects without loading each file
# into memory. Disposable copies keep the original, smaller disk limits.
MAX_BYTES = 256 * 1024 * 1024
MAX_FILE = 64 * 1024 * 1024
MAX_COPY_BYTES = 64 * 1024 * 1024
MAX_COPY_FILE = 8 * 1024 * 1024
MAX_PATCH = 500_000
LIMITATION = (
    "Disposable copies exclude Git/Smok metadata, ignored files, dependency directories, "
    "symlinks and common secret files. Host commands are not an OS sandbox and may have "
    "external effects. Checks establish only the recorded behavior, not general correctness."
)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _relative(value):
    if not isinstance(value, str) or not value or "\0" in value or "\\" in value:
        raise ValueError("Use a nonempty workspace-relative path.")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or ".." in path.parts
        or any(part.casefold() in {name.casefold() for name in EXCLUDED} for part in path.parts)
    ):
        raise ValueError("Path escapes the workspace or addresses protected metadata.")
    return path.as_posix()


def _path(root, value):
    name = _relative(value)
    path = root / name
    for item in (path, *path.parents):
        if item == root:
            break
        if item.is_symlink():
            raise ValueError("Experiment paths must not contain symlinks.")
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Experiment path escapes the workspace.")
    return path


def _excluded(name):
    parts = PurePosixPath(name).parts
    return any(
        part.casefold() in {item.casefold() for item in EXCLUDED} or secret_file(part)
        for part in parts
    )


def _git(root, args, data=None, *, check=True):
    """Fixed Git plumbing, never a shell command or a repository hook."""
    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", *args],
            cwd=root,
            env=git_environment(root),
            input=data,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Experiment Git operation failed; check Git installation.") from exc
    if len(result.stdout) > 2 * MAX_PATCH:
        raise ValueError("Experiment Git output exceeds its limit.")
    if check and result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[:2000] or "Git operation failed.")
    return result


def _files(root):
    def scan_error(exc):
        raise ValueError("Cannot list workspace files. Check directory access.") from exc

    args = ["ls-files", "-co", "--exclude-standard", "-z", "--", "."]
    names = set()
    pending = [root]
    while pending:
        directory = pending.pop()
        if (directory / ".git").is_symlink():
            raise ValueError("Cannot scan a repository with symlinked Git metadata.")
        if directory != root:
            owner = _git(directory, ["rev-parse", "--show-toplevel"], check=False)
            if owner.returncode or Path(os.fsdecode(owner.stdout).rstrip("\n")) != directory:
                raise ValueError("Initialize or repair the nested repository before checking.")
        result = _git(directory, args, check=False)
        if result.returncode:
            if directory != root or os.path.lexists(root / ".git"):
                raise ValueError("Cannot list repository files. Check Git and workspace access.")
            if "GIT_CEILING_DIRECTORIES" in git_environment(root):
                # The exported branch has no index. Use an empty, temporary one
                # to honor its own .gitignore without creating a repository there.
                with tempfile.TemporaryDirectory(prefix="smok-scan-") as index:
                    _git(root, ["init", "--quiet", "--bare", index])
                    result = _git(root, [f"--git-dir={index}", f"--work-tree={root}", *args])
            else:
                for parent, folders, files in os.walk(root, followlinks=False, onerror=scan_error):
                    path = Path(parent)
                    if path != root and ".git" in folders + files:
                        folders.clear()
                        pending.append(path)
                        continue
                    folders[:] = [
                        name
                        for name in folders
                        if not _excluded((path / name).relative_to(root).as_posix())
                        and not (path / name).is_symlink()
                    ]
                    names.update((path / name).relative_to(root).as_posix() for name in files)
                    if len(names) + len(pending) > MAX_FILES:
                        raise ValueError("Experiment exceeds 5,000 files; narrow the workspace.")
                continue
        # Git can omit an unreadable directory but still exit successfully.
        if result.stderr:
            raise ValueError("Git reported a problem listing files. Check workspace access.")
        # Git lists an embedded repo or submodule as one directory. Use its
        # own index and ignore rules, never a recursive copy of the directory.
        for raw in result.stdout.split(b"\0"):
            if not raw:
                continue
            name = (directory / os.fsdecode(raw)).relative_to(root).as_posix()
            if name in names:
                continue
            names.add(name)
            if len(names) > MAX_FILES:
                raise ValueError("Experiment exceeds 5,000 files; narrow the workspace.")
            path = root / name
            if _excluded(name) or path.is_symlink() or not path.is_dir():
                continue
            try:
                path = _path(root, name)
            except ValueError:
                continue
            if os.path.lexists(path / ".git"):
                pending.append(path)
            elif any(path.iterdir()):
                # A tracked regular file can also have become a directory.
                # Its new children are already listed by the outer repository.
                stage = _git(
                    directory,
                    ["--literal-pathspecs", "ls-files", "--stage", "-z", "--", os.fsdecode(raw)],
                )
                if any(
                    row.startswith(b"160000 ") and row.partition(b"\t")[2] == raw
                    for row in stage.stdout.split(b"\0")
                ):
                    raise ValueError("Initialize or repair the submodule before checking.")
    return sorted(names)


def _read_regular(root, name, *, copy, total):
    """Read through directory FDs so a changed symlink cannot redirect the copy."""
    parts = PurePosixPath(_relative(name)).parts
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Experiment copies accept regular files only.")
            if copy:
                if before.st_size > MAX_COPY_FILE or total + before.st_size > MAX_COPY_BYTES:
                    raise ValueError("Experiment copy exceeds 8 MiB per file or 64 MiB total.")
            elif before.st_size > MAX_FILE or total + before.st_size > MAX_BYTES:
                raise ValueError("Source scan exceeds 64 MiB per file or 256 MiB total.")
            remaining = before.st_size
            digest = hashlib.sha256()
            raw = bytearray() if copy else None
            while remaining:
                block = stream.read(min(remaining, 1024 * 1024))
                if not block:
                    break
                digest.update(block)
                if copy:
                    raw.extend(block)
                remaining -= len(block)
            after = os.fstat(stream.fileno())
            if (
                remaining
                or stream.read(1)
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns
            ):
                raise ValueError("Source changed during the scan. Retry after it settles.")
        return digest.hexdigest(), before.st_mode & 0o777, before.st_size, raw
    finally:
        os.close(directory)


def _capture(root, destination=None, paths=None):
    selected = None
    if paths is not None:
        if not isinstance(paths, list) or not paths or len(paths) > 100:
            raise ValueError("Choose 1–100 relative evidence paths.")
        selected = [_relative(path) for path in paths]
    manifest, skipped, total = {}, [], 0
    for name in _files(root):
        if selected is not None and not any(
            name == p or name.startswith(p + "/") for p in selected
        ):
            continue
        if _excluded(name):
            skipped.append(name)
            continue
        try:
            path = _path(root, name)
        except ValueError:
            skipped.append(name)
            continue
        if not path.exists():
            continue
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            skipped.append(name)
            continue
        try:
            digest, mode, size, raw = _read_regular(
                root, name, copy=destination is not None, total=total
            )
        except OSError as exc:
            raise ValueError(
                "Source changed or became unreadable during the experiment copy."
            ) from exc
        total += size
        manifest[name] = {"sha256": digest, "mode": mode}
        if destination is not None:
            target = _path(destination, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            target.chmod(mode)
    return manifest, skipped


def fingerprint(root, command, settings=None, paths=None, observed=None):
    """Recompute before displaying a saved promise as current; never expose env values.

    `observed` keeps the files that were read, for several results shown together.
    """
    root = Path(root).resolve()
    settings = settings or ProjectSettings(root)
    observed, scope = {} if observed is None else observed, (root, json.dumps(paths))
    if scope not in observed:
        observed[scope] = _capture(root, paths=paths)
    files, skipped = observed[scope]
    command_env = command_environment(settings) or os.environ
    environment = {
        "platform": platform.platform(),
        "python": sys.version,
        "executable": sys.executable,
        "variables_sha256": _digest(
            {
                key: command_env.get(key)
                for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "PYTHONPATH", "VIRTUAL_ENV")
            }
        ),
        "sandbox": asdict(settings.sandbox),
    }
    if context := runtime_context(settings):
        environment["python_environment"] = context
    value = {"files": files, "command": command, "environment": environment}
    return {
        "fingerprint": _digest(value),
        "source_sha256": _digest(files),
        "environment_sha256": _digest(environment),
        "files": files,
        "command": command,
        "paths": paths,
        "excluded": skipped[:100],
        "scope": "Selected source bytes, command and observed environment; secret environment "
        "variables, installed dependencies and remote service state are not fingerprinted.",
    }


def evidence_current(root, report, settings=None, observed=None):
    """A read-only freshness check for persisted promise or undo evidence."""
    saved = report.get("evidence", report.get("baseline", {}))
    if not isinstance(saved, dict) or not isinstance(saved.get("command"), str):
        return {"current": False, "reason": "No comparable fingerprint was recorded."}
    try:
        current = fingerprint(root, saved["command"], settings, saved.get("paths"), observed)
    except (ValueError, OSError, ToolError) as exc:
        return {"current": False, "reason": str(exc)}
    fresh = current["fingerprint"] == saved.get("fingerprint")
    return {
        "current": fresh,
        "reason": "Observed source and environment match."
        if fresh
        else "Source or observed environment changed; rerun the check.",
        "fingerprint": current["fingerprint"],
    }


def _command(data):
    command = data.get("command")
    if (
        not isinstance(command, str)
        or not command.strip()
        or len(command) > 8000
        or "\0" in command
    ):
        raise ValueError("Provide a check command of at most 8,000 characters.")
    timeout = data.get("timeout_seconds", 30)
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("Check timeout must be 1–120 seconds.")
    return command, timeout


def validate_request(kind, data, *, blocked_origins=()):
    """Reject malformed request data before creating a run or requesting approval."""
    if not isinstance(data, dict):
        raise ValueError("Experiment data must be an object.")
    if kind == "browser":
        from smok.workbench.browser import validate

        validate(data, blocked_origins)
        return
    if kind in {"compare", "hypotheses", "promise"}:
        _command(data)
    elif kind == "undo":
        if type(data.get("checkpoint")) is not int or data["checkpoint"] < 1:
            raise ValueError("Choose a positive checkpoint ID.")
        if data.get("command"):
            _command(data)
    elif kind == "failure":
        if data.get("scenario", "failed_command") not in {
            "failed_command",
            "interrupted_process",
            "server_exit",
        }:
            raise ValueError("Choose failed_command, interrupted_process or server_exit.")
    elif kind != "consumers":
        raise ValueError("Unknown workbench experiment.")
    if kind == "undo" or (kind == "promise" and "paths" in data):
        paths = data.get("paths")
        if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
            raise ValueError("Choose 1–100 relative paths.")
        for path in paths:
            _relative(path)
    patches = [data[key] for key in ("patch", "broken_patch") if key in data]
    if kind == "compare":
        variants = data.get("variants")
        if not isinstance(variants, list) or not 2 <= len(variants) <= 3:
            raise ValueError("Compare two or three explicit variants.")
        for variant in variants:
            if not isinstance(variant, dict):
                raise ValueError("Each variant must be an object.")
            if "label" in variant and (
                not isinstance(variant["label"], str) or len(variant["label"]) > 200
            ):
                raise ValueError("Variant labels must be at most 200 characters.")
            if "patch" in variant:
                patches.append(variant["patch"])
            source = variant.get("source", {"type": "current"})
            if not isinstance(source, dict) or source.get("type", "current") not in {
                "current",
                "checkpoint",
                "candidate",
            }:
                raise ValueError("Source must be current, checkpoint or council candidate.")
            if source.get("type") == "checkpoint" and (
                type(source.get("id")) is not int
                or source["id"] < 1
                or source.get("side", "after") not in {"before", "after"}
            ):
                raise ValueError("Choose a checkpoint ID and before/after snapshot.")
            if source.get("type") == "candidate" and (
                not isinstance(source.get("run"), str)
                or not re.fullmatch(r"[a-f0-9]{12}", source["run"])
                or not isinstance(source.get("candidate"), str)
                or not re.fullmatch(r"[a-z0-9_-]{1,40}", source["candidate"])
            ):
                raise ValueError("Choose a valid council run and candidate name.")
    if kind == "hypotheses":
        hypotheses = data.get("hypotheses")
        if not isinstance(hypotheses, list) or len(hypotheses) != 2:
            raise ValueError("Provide exactly two hypotheses and their predictions.")
        for item in hypotheses:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("title"), str)
                or not 1 <= len(item["title"]) <= 2000
            ):
                raise ValueError("Each hypothesis needs a title.")
            expected = item.get("expect")
            if (
                not isinstance(expected, dict)
                or type(expected.get("exit_code")) is not int
                or set(expected) - {"exit_code", "contains"}
            ):
                raise ValueError("Each prediction needs exit_code and optional contains text.")
            if "contains" in expected and (
                not isinstance(expected["contains"], str)
                or not 1 <= len(expected["contains"]) <= 2000
            ):
                raise ValueError("Predicted output must be 1–2,000 characters.")
    if kind == "consumers":
        consumers = data.get("consumers")
        if not isinstance(consumers, list) or not 1 <= len(consumers) <= 5:
            raise ValueError("Choose 1–5 explicitly registered consumers.")
        if "patch" not in data:
            raise ValueError("Consumer rehearsal needs a patch.")
        for item in consumers:
            if not isinstance(item, dict):
                raise ValueError("Each registered consumer must be an object.")
            _relative(item.get("path"))
            _command(
                {"command": item.get("check"), "timeout_seconds": data.get("timeout_seconds", 30)}
            )
    for patch in patches:
        if not isinstance(patch, str) or not patch or len(patch) > MAX_PATCH or "\0" in patch:
            raise ValueError("Provide a nonempty unified patch smaller than 500 KB.")


def _diff(before, after, fromfile, tofile):
    """A patch that Git can apply: only a newline ends a line, and a missing one is marked."""
    lines = difflib.unified_diff(
        list(io.StringIO(before)), list(io.StringIO(after)), fromfile=fromfile, tofile=tofile
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )


def _patch(root, text, *, reverse=False):
    if not isinstance(text, str) or not text or len(text) > MAX_PATCH or "\0" in text:
        raise ValueError("Provide a nonempty unified patch smaller than 500 KB.")
    raw = text.encode()
    names = _git(root, ["apply", "--numstat", "-z", "-"], raw).stdout.split(b"\0")
    for record in names:
        if not record:
            continue
        parts = record.split(b"\t", 2)
        if len(parts) != 3 or not parts[2]:
            raise ValueError(
                "Renames and complex binary patches are not supported in this preview."
            )
        name = os.fsdecode(parts[2])
        if _excluded(name):
            raise ValueError("Patch addresses an excluded or protected file.")
        _path(root, name)
    args = ["apply", "--whitespace=nowarn", *(["--reverse"] if reverse else [])]
    _git(root, [*args, "--check", "-"], raw)
    _git(root, [*args, "-"], raw)
    # Patch-created links must never become a route out of this disposable copy.
    for directory, folders, files in os.walk(root, followlinks=False):
        if ".git" in folders:
            folders.remove(".git")
        if any((Path(directory) / name).is_symlink() for name in folders + files):
            raise ValueError("Experiment patches cannot introduce symlinks.")


class Lab:
    def __init__(self, root, settings=None, *, permission_mode=None, blocked_origins=()):
        self.root = Path(root).resolve(strict=True)
        self.settings = settings or ProjectSettings(self.root)
        self.permission_mode = permission_mode
        self.blocked_origins = tuple(blocked_origins)

    async def run(self, kind, data, approver=None):
        validate_request(kind, data, blocked_origins=self.blocked_origins)
        if kind not in {
            "compare",
            "hypotheses",
            "promise",
            "undo",
            "consumers",
            "failure",
            "browser",
        }:
            raise ValueError("Unknown workbench experiment.")
        if kind == "browser":
            from smok.workbench.browser import run_browser

            return await run_browser(
                self.root,
                self.settings,
                data,
                approver,
                permission_mode=self.permission_mode,
                blocked_origins=self.blocked_origins,
            )
        with tempfile.TemporaryDirectory(prefix="smok-lab-") as directory:
            base = Path(directory)
            result = await getattr(self, "_" + kind)(base, data, approver)
        return {"kind": kind, "limitation": LIMITATION, **result}

    def _copy(self, base, name, source=None):
        target = base / name
        target.mkdir()
        source = source or {"type": "current"}
        if not isinstance(source, dict):
            raise ValueError("Experiment source must be an object.")
        kind = source.get("type", "current")
        skipped = []
        if kind == "current":
            _, skipped = _capture(self.root, target)
        elif kind == "candidate":
            run, candidate = source.get("run"), source.get("candidate")
            if not isinstance(run, str) or not re.fullmatch(r"[a-f0-9]{12}", run):
                raise ValueError("Invalid council run ID.")
            if not isinstance(candidate, str) or not re.fullmatch(r"[a-z0-9_-]{1,40}", candidate):
                raise ValueError("Invalid council candidate.")
            owned = state_path(self.root, "team", "runs", run, candidate)
            if owned.is_symlink() or not owned.is_dir():
                raise ValueError("Council candidate is unavailable.")
            _, skipped = _capture(owned, target)
        elif kind == "checkpoint":
            record, checkpoints = self._checkpoint(source.get("id"))
            side = source.get("side", "after")
            if side not in {"before", "after"} or side not in record:
                raise ValueError("Checkpoint has no requested completed snapshot.")
            total = 0
            entries = record[side]["entries"]
            if len(entries) > MAX_FILES:
                raise ValueError("Checkpoint exceeds experiment file limit.")
            for name, entry in entries.items():
                if _excluded(name) or entry.get("kind") != "file":
                    skipped.append(name)
                    continue
                raw = checkpoints._blob(entry)
                total += len(raw)
                if len(raw) > MAX_COPY_FILE or total > MAX_COPY_BYTES:
                    raise ValueError("Checkpoint exceeds experiment byte limit.")
                path = _path(target, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                path.chmod(entry["mode"] & 0o777)
        else:
            raise ValueError("Source must be current, checkpoint or council candidate.")
        # A standalone repository stops Git plumbing from searching parent directories.
        _git(target, ["init", "--quiet"])
        return target, skipped

    def _checkpoint(self, identifier):
        if type(identifier) is not int or identifier < 1:
            raise ValueError("Choose a positive checkpoint ID.")
        checkpoints = Checkpoints(self.root)
        checkpoints._load()
        record = next((item for item in checkpoints.history if item.get("id") == identifier), None)
        if record is None or not record.get("after") or record.get("abandoned"):
            raise ValueError("Choose an available completed checkpoint.")
        return record, checkpoints

    async def _check(self, path, command, seconds, approver):
        settings = ProjectSettings(
            path, data={"sandbox": asdict(self.settings.sandbox), "lsp_servers": []}
        )
        inherit_runtime(settings, self.settings)
        registry = ToolRegistry(Workspace(path), settings=settings)
        registry.enable_hooks = False
        registry.allowed_tools = {"run_shell"}
        try:
            prepared = registry.prepare(
                ToolCall(
                    "workbench-check",
                    "run_shell",
                    json.dumps({"command": command, "timeout_seconds": seconds}),
                )
            )
            policy = PermissionPolicy(self.settings, self.permission_mode)
            permitted, decision = policy.allowed(prepared), None
            if not permitted and approver is not None:
                decision = await approver(prepared)
                permitted = decision in (True, "always")
                if decision == "always":
                    policy.remember(prepared)
            if not permitted:
                missed = isinstance(decision, Unanswered)
                return {
                    "status": "unanswered" if missed else "denied",
                    "ok": False,
                    "command": command,
                    "output": "Nobody answered in time." if missed else "Permission denied.",
                    "exit_code": None,
                }
            try:
                output = await registry.execute(prepared, approved=True)
                status, ok = "passed", True
            except (ToolError, OSError) as exc:
                output, status, ok = str(exc), "failed", False
            match = re.search(r"^Exit code: (-?\d+)", output)
            timed_out = output.startswith("Timed out after")
            exit_code = int(match[1]) if match else None
            if timed_out:
                status, ok = "timed_out", False
            elif exit_code not in (None, 0):
                status, ok = "failed", False
            return {
                "status": status,
                "ok": ok,
                "command": command,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "output": output[:12000],
                "output_truncated": len(output) > 12000,
            }
        finally:
            await registry.close()

    async def _compare(self, base, data, approver):
        command, timeout = _command(data)
        variants = data.get("variants")
        if not isinstance(variants, list) or not 2 <= len(variants) <= 3:
            raise ValueError("Compare two or three explicit variants.")
        runs = []
        for index, variant in enumerate(variants):
            if not isinstance(variant, dict):
                raise ValueError("Each variant must be an object.")
            label = variant.get("label", f"Variant {index + 1}")
            if not isinstance(label, str) or len(label) > 200:
                raise ValueError("Variant labels must be at most 200 characters.")
            target, skipped = self._copy(base, f"variant-{index}", variant.get("source"))
            if variant.get("patch"):
                _patch(target, variant["patch"])
            before, _ = _capture(target)
            result = await self._check(target, command, timeout, approver)
            after, _ = _capture(target)
            runs.append(
                {
                    "label": label,
                    "source": variant.get("source", {"type": "current"}),
                    "source_sha256": _digest(before),
                    "check_changed_source": before != after,
                    "excluded": skipped[:100],
                    **result,
                }
            )
        comparable = all(
            item["status"] not in {"denied", "unanswered"}
            and item["exit_code"] is not None
            and not item["output_truncated"]
            for item in runs
        )
        same = comparable and len({(item["exit_code"], item["output"]) for item in runs}) == 1
        return {
            "status": "measured" if comparable else "inconclusive",
            "runs": runs,
            "same_observed_output": same,
            "selected": None,
        }

    async def _hypotheses(self, base, data, approver):
        command, timeout = _command(data)
        hypotheses = data.get("hypotheses")
        if not isinstance(hypotheses, list) or len(hypotheses) != 2:
            raise ValueError("Provide exactly two hypotheses and their predicted observations.")
        for item in hypotheses:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("title"), str)
                or not 1 <= len(item["title"]) <= 2000
            ):
                raise ValueError("Each hypothesis needs a title.")
            expected = item.get("expect")
            if (
                not isinstance(expected, dict)
                or type(expected.get("exit_code")) is not int
                or set(expected) - {"exit_code", "contains"}
            ):
                raise ValueError("Each prediction needs exit_code and optional contains text.")
            if "contains" in expected and (
                not isinstance(expected["contains"], str)
                or not 1 <= len(expected["contains"]) <= 2000
            ):
                raise ValueError("Predicted output must be 1–2,000 characters.")
        target, _ = self._copy(base, "experiment")
        result = await self._check(target, command, timeout, approver)
        matches = []
        decisive = result["exit_code"] is not None and not result["output_truncated"]
        for index, item in enumerate(hypotheses):
            expected = item["expect"]
            matched = (
                decisive
                and result["exit_code"] == expected["exit_code"]
                and expected.get("contains", "") in result["output"]
            )
            if matched:
                matches.append(index)
        return {
            "status": "measured" if len(matches) == 1 else "inconclusive",
            "result": result,
            "hypotheses": hypotheses,
            "supported_prediction": matches[0] if len(matches) == 1 else None,
            "detail": "A matching prediction is evidence from this experiment, "
            "not proof of the explanation.",
        }

    async def _promise(self, base, data, approver):
        command, timeout = _command(data)
        evidence = fingerprint(self.root, command, self.settings, data.get("paths"))
        target, _ = self._copy(base, "baseline")
        before, _ = _capture(target)
        result = await self._check(target, command, timeout, approver)
        after, _ = _capture(target)
        current = fingerprint(self.root, command, self.settings, data.get("paths"))
        copied_evidence, _ = _capture(target, paths=data.get("paths"))
        stable = (
            before == after
            and copied_evidence == evidence["files"]
            and evidence["fingerprint"] == current["fingerprint"]
        )
        broken = None
        if data.get("broken_patch"):
            broken_root, _ = self._copy(base, "broken")
            _patch(broken_root, data["broken_patch"])
            broken = await self._check(broken_root, command, timeout, approver)
        detects = bool(result["ok"] and broken and broken["exit_code"] not in (None, 0))
        return {
            "status": "passed"
            if result["ok"] and stable and (broken is None or detects)
            else "unverified",
            "result": result,
            "evidence": evidence,
            "source_unchanged": stable,
            "broken_result": broken,
            "detects_deliberate_break": detects if broken is not None else None,
            "final_bytes_verified": bool(result["ok"] and stable),
            "detail": "A deliberate failure may have unrelated causes; inspect its output "
            "before accepting test sensitivity.",
        }

    async def _undo(self, base, data, approver):
        record, checkpoints = self._checkpoint(data.get("checkpoint"))
        paths = data.get("paths")
        if not isinstance(paths, list) or not paths or len(paths) > 100:
            raise ValueError("Select 1–100 paths changed by the checkpoint.")
        paths = [_relative(path) for path in paths]
        if any(path not in record.get("changes", []) for path in paths):
            raise ValueError("Every selected path must have changed in this checkpoint.")
        target, _ = self._copy(base, "undo-preview")
        pieces = []
        for name in paths:
            old = record["before"]["entries"].get(name)
            new = record["after"]["entries"].get(name)
            if any(item and item.get("kind") != "file" for item in (old, new)):
                raise ValueError("Purpose undo currently previews regular text files only.")
            if old and new and old["mode"] != new["mode"]:
                raise ValueError("Purpose undo cannot combine text and mode changes.")
            try:
                a = checkpoints._blob(old).decode() if old else ""
                b = checkpoints._blob(new).decode() if new else ""
            except UnicodeError as exc:
                raise ValueError("Purpose undo currently previews UTF-8 text files only.") from exc
            if "\0" in a + b:
                raise ValueError("Purpose undo cannot preview binary files.")
            pieces.append(
                _diff(
                    a, b, f"a/{name}" if old else "/dev/null", f"b/{name}" if new else "/dev/null"
                )
            )
        forward = "".join(pieces)
        before, _ = _capture(target)
        baseline = fingerprint(self.root, "", self.settings)
        try:
            _patch(target, forward, reverse=True)
        except ValueError as exc:
            return {
                "status": "conflict",
                "conflicts": paths,
                "detail": str(exc),
                "patch": "",
                "baseline": baseline,
            }
        diff = []
        for name in paths:
            old_path, new_path = _path(self.root, name), _path(target, name)
            a = old_path.read_text() if old_path.exists() else ""
            b = new_path.read_text() if new_path.exists() else ""
            diff.append(
                _diff(
                    a,
                    b,
                    f"a/{name}" if old_path.exists() else "/dev/null",
                    f"b/{name}" if new_path.exists() else "/dev/null",
                )
            )
        patch = "".join(diff)
        if len(patch) > MAX_PATCH:
            raise ValueError("Undo proposal exceeds 500 KB.")
        result = None
        if data.get("command"):
            command, timeout = _command(data)
            result = await self._check(target, command, timeout, approver)
        after, _ = _capture(target)
        return {
            "status": "preview",
            "checkpoint": record["id"],
            "paths": paths,
            "conflicts": [],
            "patch": patch,
            "baseline": baseline,
            "result": result,
            "changed_files": sorted(
                name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
            ),
            "applied": False,
            "detail": "Textual reverse patch only. Later edits with conflicting context are "
            "refused; semantic dependencies require review. "
            "Explicit approval is required to apply.",
        }

    async def _consumers(self, base, data, approver):
        consumers = data.get("consumers")
        if not isinstance(consumers, list) or not 1 <= len(consumers) <= 5:
            raise ValueError("Choose 1–5 explicitly registered consumers.")
        runs = []
        for index, item in enumerate(consumers):
            if not isinstance(item, dict):
                raise ValueError("Each registered consumer must be an object.")
            source = _path(self.root, item.get("path"))
            if not source.is_dir():
                raise ValueError("Registered consumer directory is unavailable.")
            command, timeout = _command(
                {"command": item.get("check"), "timeout_seconds": data.get("timeout_seconds", 30)}
            )
            target = base / f"consumer-{index}"
            target.mkdir()
            _capture(source, target)
            _git(target, ["init", "--quiet"])
            baseline = await self._check(target, command, timeout, approver)
            # A new copy prevents a baseline command's mutations contaminating the rehearsal.
            changed = base / f"consumer-changed-{index}"
            changed.mkdir()
            _capture(source, changed)
            _git(changed, ["init", "--quiet"])
            try:
                _patch(changed, data.get("patch"))
            except ValueError as exc:
                runs.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "status": "conflict",
                        "baseline": baseline,
                        "detail": str(exc),
                    }
                )
                continue
            result = await self._check(changed, command, timeout, approver)
            runs.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "status": "passed" if baseline["ok"] and result["ok"] else "failed",
                    "baseline": baseline,
                    "result": result,
                }
            )
        return {
            "status": "passed"
            if all(item["status"] == "passed" for item in runs)
            else "inconclusive",
            "runs": runs,
            "detail": "Patch paths are relative to each registered consumer. "
            "No other projects are discovered or copied.",
        }

    async def _failure(self, base, data, approver):
        scenario = data.get("scenario", "failed_command")
        fixtures = {
            "failed_command": ("print('controlled failure'); raise SystemExit(23)", 20),
            "interrupted_process": ("import time; print('started', flush=True); time.sleep(60)", 1),
            # A plain TCP server: HTTPServer resolves the host name while binding, which
            # can take longer than the guard timeout on some machines.
            "server_exit": (
                "from socketserver import BaseRequestHandler, TCPServer\n"
                "s = TCPServer(('127.0.0.1', 0), BaseRequestHandler)\n"
                "print('server started', flush=True)\ns.server_close()\nraise SystemExit(17)",
                20,
            ),
        }
        if scenario not in fixtures:
            raise ValueError("Choose failed_command, interrupted_process or server_exit.")
        target = base / "owned-failure-fixture"
        target.mkdir()
        source, timeout = fixtures[scenario]
        (target / "fixture.py").write_text(source)
        if self.settings.sandbox.backend == "docker":
            python = "python3"
        elif getattr(sys, "frozen", False):
            executable = shutil.which("python3") or shutil.which("python")
            if not executable:
                raise ValueError(
                    "Failure rehearsal needs Python 3 on PATH when running the desktop bundle. "
                    "Install Python 3 or choose the configured Docker backend."
                )
            python = shlex.quote(executable)
        else:
            python = shlex.quote(sys.executable)
        result = await self._check(target, python + " fixture.py", timeout, approver)
        observed = (
            result.get("timed_out")
            if scenario == "interrupted_process"
            else result["exit_code"] == (23 if scenario == "failed_command" else 17)
        )
        return {
            "status": "passed" if observed else "inconclusive",
            "scenario": scenario,
            "result": result,
            "detail": "Only a disposable lab fixture was interrupted. This does not simulate "
            "killing the Smok app or prove application recovery.",
        }
