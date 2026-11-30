"""Retention for regenerable Smok state. Sessions and checkpoints are never touched."""

import shutil
import time
from pathlib import Path

from smok.state import state_path
from smok.team.worktrees import git
from smok.tools.files import ToolError


def _size(path):
    if path.is_symlink() or path.is_file():
        return path.lstat().st_size
    return sum(p.lstat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def plan(root, *, days=30, now=None):
    """List old tool-output archives, team run folders, and expired share snapshots."""
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError("Retention must be a whole number of days from 0 to 3650.")
    root = Path(root).resolve()
    cutoff = (now or time.time()) - days * 86400
    rows = []

    def consider(kind, directory, pattern):
        if not directory.is_dir() or directory.is_symlink():
            return
        for path in sorted(directory.glob(pattern)):
            if path.is_symlink() or path.lstat().st_mtime >= cutoff:
                continue
            rows.append({"kind": kind, "path": path, "bytes": _size(path)})

    consider("tool output", state_path(root, "outputs"), "*.txt")
    consider("team run", state_path(root, "team", "runs"), "*")
    shares = state_path(root, "shares")
    if shares.is_dir() and not shares.is_symlink():
        import json

        for path in sorted(shares.glob("*.json")):
            try:
                expired = json.loads(path.read_text())["expires"] < (now or time.time())
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if expired and not path.is_symlink():
                rows.append({"kind": "expired share", "path": path, "bytes": _size(path)})
    return rows


def apply(root, rows):
    """Remove planned items; returns bytes freed. Worktrees are unregistered through Git."""
    root = Path(root).resolve()
    state = state_path(root).resolve()
    freed, pruned = 0, False
    for row in rows:
        path = row["path"]
        if not path.resolve().is_relative_to(state) or path.is_symlink():
            raise ToolError("Cleanup refuses a path outside this workspace's Smok state.")
        if row["kind"] == "team run":
            for worker in sorted(path.iterdir()):
                if worker.is_dir() and (worker / ".git").exists():
                    try:
                        git(root, "worktree", "remove", "--force", str(worker))
                    except ToolError:
                        pass  # already unregistered; the folder is removed below
            shutil.rmtree(path, ignore_errors=True)
            pruned = True
        else:
            path.unlink(missing_ok=True)
        freed += row["bytes"]
    if pruned:
        try:
            git(root, "worktree", "prune")
        except ToolError:
            pass
    return freed


def describe(rows):
    totals = {}
    for row in rows:
        count, size = totals.get(row["kind"], (0, 0))
        totals[row["kind"]] = (count + 1, size + row["bytes"])
    return [
        f"{kind}: {count} item(s), {size / 1_048_576:.1f} MiB"
        for kind, (count, size) in sorted(totals.items())
    ]
