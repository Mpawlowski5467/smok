"""Retention for regenerable Smok state. Sessions and checkpoints are never touched.

Team snapshot refs past the retention period are removed as well. They pin the starting
revision of old team runs and session replays, so only refs older than the cutoff go;
replaying a session older than that may then need an explicit base revision.
"""

import re
import shutil
import time
from pathlib import Path

from smok.state import state_path
from smok.team.worktrees import git, repository_status, worktree_records
from smok.tools.files import ToolError

SNAPSHOT_REFS = "refs/smok/snapshots/"
SNAPSHOT_REF = re.compile(re.escape(SNAPSHOT_REFS) + r"[0-9a-f]{40,64}")
REF_KIND = "team snapshot ref"


def _size(path):
    if path.is_symlink() or path.is_file():
        return path.lstat().st_size
    return sum(p.lstat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def _snapshot_refs(root, cutoff):
    """Snapshot refs in this workspace's own repository whose commit predates the cutoff."""
    try:
        if not repository_status(root)["ready"]:
            return []  # no repository, or one that belongs to a parent folder
        raw = git(
            root,
            "for-each-ref",
            "--format=%(refname) %(objectname) %(committerdate:unix)",
            SNAPSHOT_REFS,
            limit=64 * 1024 * 1024,
        )
    except (ToolError, OSError):
        return []
    rows = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        name, _, rest = line.partition(" ")
        commit, _, stamp = rest.partition(" ")
        # A snapshot ref is named after its own commit; anything else is not ours to remove.
        if not SNAPSHOT_REF.fullmatch(name) or name != SNAPSHOT_REFS + commit:
            continue
        if stamp.isdigit() and int(stamp) < cutoff:
            # The ref itself is tiny; Git reclaims the snapshot's objects at its next gc.
            rows.append({"kind": REF_KIND, "ref": name, "commit": commit, "bytes": 0})
    return rows


def plan(root, *, days=30, now=None):
    """List old tool outputs, team run folders and snapshot refs, and expired shares."""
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
    rows.extend(_snapshot_refs(root, cutoff))
    # Earlier versions could share a read-only copy; nothing opens these any more.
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
    """Remove planned items; returns bytes freed. Worktrees are unregistered through Git.

    Snapshot refs are deleted only while they still point at the planned commit. No gc is
    run on the user's repository; Git reclaims the unreferenced snapshots on its own.
    """
    root = Path(root).resolve()
    state = state_path(root).resolve()
    freed, pruned, refs = 0, False, []
    for row in rows:
        if row["kind"] == REF_KIND:
            name, commit = row["ref"], row["commit"]
            if not SNAPSHOT_REF.fullmatch(name) or name != SNAPSHOT_REFS + commit:
                raise ToolError("Cleanup refuses a ref outside Smok's snapshot namespace.")
            refs.append(f"delete {name} {commit}\n")
            continue
        path = row["path"]
        if not path.resolve().is_relative_to(state) or path.is_symlink():
            raise ToolError("Cleanup refuses a path outside this workspace's Smok state.")
        if row["kind"] == "team run":
            for worker in sorted(path.iterdir()):
                if worker.is_dir() and (worker / ".git").exists():
                    try:
                        with worktree_records(root):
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
            with worktree_records(root):
                git(root, "worktree", "prune")
        except ToolError:
            pass
    if refs:
        if not repository_status(root)["ready"]:
            raise ToolError("Cleanup removes snapshot refs only from this workspace's repository.")
        try:
            git(root, "update-ref", "--stdin", input="".join(refs).encode())
        except ToolError:
            # One transaction is all or nothing; a ref that moved must not keep the rest.
            for line in refs:
                try:
                    git(root, "update-ref", "--stdin", input=line.encode())
                except ToolError:
                    pass
    return freed


def describe(rows):
    totals = {}
    for row in rows:
        count, size = totals.get(row["kind"], (0, 0))
        totals[row["kind"]] = (count + 1, size + row["bytes"])
    return [
        f"{kind}: {count} item(s), "
        + ("space returns at Git's next gc" if kind == REF_KIND else f"{size / 1_048_576:.1f} MiB")
        for kind, (count, size) in sorted(totals.items())
    ]
