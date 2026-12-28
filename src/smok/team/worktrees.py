"""Private snapshot commits and detached candidates; never change the user's index or HEAD."""

import fcntl
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from smok.checkpoints import git_environment
from smok.state import state_path
from smok.tools.files import ToolError

EXCLUDE = [".", ":(exclude).smok", ":(exclude).smok/**", ":(exclude).venv", ":(exclude).venv/**"]
PATCH_LIMIT = 2 * 1024 * 1024


def patch_bytes(patch):
    """Exact Git output of a patch from Worktrees.patch, including bytes that are not UTF-8."""
    return patch.encode("utf-8", errors="surrogateescape")


def patch_text(patch):
    """Display form of such a patch: undecodable bytes become U+FFFD, so it is valid JSON."""
    return patch_bytes(patch).decode("utf-8", errors="replace")


def git(root, *args, env=None, input=None, limit=4 * 1024 * 1024, check=True):
    try:
        result = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            cwd=root,
            env=env or git_environment(),
            input=input,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError("Git workspace operation could not finish within 60 seconds.") from exc
    if check and result.returncode:
        raise ToolError(
            "Git workspace operation failed: " + result.stderr.decode(errors="replace")[:2000]
        )
    if len(result.stdout) > limit:
        raise ToolError("Git workspace output exceeds the capture limit.")
    return result.stdout


@contextmanager
def worktree_records(root):
    """Change a repository's worktree records one at a time.

    Git reads every record while it adds or removes a worktree, and fails on one that
    another Git process has only half written, so two candidates starting together could
    lose one. The records belong to the repository, not to one checkout or process, so the
    lock is in the shared Git directory.
    """
    shared = Path(root, os.fsdecode(git(root, "rev-parse", "--git-common-dir")).rstrip("\n"))
    descriptor = None
    try:
        try:
            descriptor = os.open(
                shared / "smok-worktrees.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
            )
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        except OSError as exc:
            raise ToolError("The repository's worktrees could not be locked.") from exc
        yield
    finally:
        if descriptor is not None:
            os.close(descriptor)


def no_filters(root):
    names = git(
        root,
        "config",
        "--null",
        "--name-only",
        "--get-regexp",
        r"^filter\..*\.(clean|smudge|process|required)$",
        check=False,
    ).split(b"\0")
    overrides = []
    for raw in names:
        if raw:
            name = raw.decode("utf-8")
            overrides += ["-c", name + ("=false" if name.endswith(".required") else "=")]
    return overrides


def repository_status(root):
    """Read-only prerequisite check shared by council, edit workers and their UI."""
    root = Path(root).resolve(strict=True)
    try:
        raw = git(root, "rev-parse", "--show-toplevel", check=False)
    except ToolError:
        return {
            "ready": False,
            "state": "unavailable",
            "can_initialize": False,
            "message": "Git could not run. Install Git or check project access, then retry.",
        }
    if not raw.strip():
        existing = any(
            (path / ".git").exists() or (path / ".git").is_symlink()
            for path in (root, *root.parents)
        )
        return {
            "ready": False,
            "state": "unavailable" if existing else "not_initialized",
            "can_initialize": not existing,
            "message": (
                "This project's Git repository could not be read. Repair its Git setup before "
                "using council or edit workers."
                if existing
                else "Council and edit workers need Git to keep their changes in isolated copies. "
                "Choose Initialize Git for this project, or open an existing repository. "
                "Ordinary chat and file tools are available now."
            ),
        }
    top = Path(os.fsdecode(raw).strip()).resolve()
    if top != root:
        return {
            "ready": False,
            "state": "nested",
            "can_initialize": False,
            "repository_root": str(top),
            "message": "Council and edit workers need the repository root. Open "
            + str(top)
            + " as your project to use isolated worktrees.",
        }
    return {
        "ready": True,
        "state": "ready",
        "can_initialize": False,
        "repository_root": str(top),
        "message": "Git is ready for council and edit workers.",
    }


def initialize_repository(root):
    """Explicit user action only: initialize metadata without staging or committing files."""
    status = repository_status(root)
    if status["ready"]:
        return status
    if not status["can_initialize"]:
        raise ToolError(status["message"])
    git(root, "init", "--quiet", "--template=", "--initial-branch=main")
    status = repository_status(root)
    if not status["ready"]:
        raise ToolError(status["message"])
    return status


def root_check(root):
    status = repository_status(root)
    if not status["ready"]:
        raise ToolError(status["message"])


def snapshot(root):
    root_check(root)
    paths = set(
        git(root, "ls-files", "-co", "--exclude-standard", "-z", "--", *EXCLUDE).split(b"\0")
    )
    head = None
    try:
        head = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    except ToolError:
        pass
    if head:
        paths.update(git(root, "ls-tree", "-rz", "--name-only", head).split(b"\0"))
    paths = sorted(
        p
        for p in paths
        if p and p not in {b".smok", b".venv"} and not p.startswith((b".smok/", b".venv/"))
    )
    if any(
        row.startswith(b"160000 ") for row in git(root, "ls-files", "--stage", "-z").split(b"\0")
    ):
        raise ToolError(
            "Team snapshots do not support submodules; use a repository without gitlinks."
        )
    total = 0
    for raw in paths:
        path = root / os.fsdecode(raw)
        if path.is_symlink():
            continue
        if path.is_file():
            total += path.stat().st_size
    if total > 50 * 1024 * 1024 or len(paths) > 20000:
        raise ToolError(
            "Team snapshot exceeds 50 MiB or 20,000 files. Narrow the repository first."
        )
    index = state_path(root, "team", "index-" + uuid4().hex)
    index.parent.mkdir(parents=True, exist_ok=True)
    env = {
        **git_environment(),
        "GIT_INDEX_FILE": str(index),
        "GIT_AUTHOR_NAME": "Smok",
        "GIT_AUTHOR_EMAIL": "smok@localhost",
        "GIT_COMMITTER_NAME": "Smok",
        "GIT_COMMITTER_EMAIL": "smok@localhost",
    }
    filters = no_filters(root)
    try:
        git(root, *filters, "read-tree", head or "--empty", env=env)
        git(
            root,
            *filters,
            "rm",
            "--cached",
            "-r",
            "--ignore-unmatch",
            "--",
            ".smok",
            ".venv",
            env=env,
        )
        if paths:
            git(
                root,
                *filters,
                "--literal-pathspecs",
                "add",
                "-A",
                "-f",
                "--pathspec-from-file=-",
                "--pathspec-file-nul",
                env=env,
                input=b"\0".join(paths) + b"\0",
            )
        tree = git(root, *filters, "write-tree", env=env).decode().strip()
        commit = (
            git(root, *filters, "commit-tree", tree, env=env, input=b"Smok isolated run snapshot\n")
            .decode()
            .strip()
        )
        git(root, "update-ref", "refs/smok/snapshots/" + commit, commit)
        return commit, tree
    finally:
        index.unlink(missing_ok=True)
        Path(str(index) + ".lock").unlink(missing_ok=True)


class Worktrees:
    def __init__(self, root, id=None):
        self.root = root
        self.id = id or uuid4().hex[:12]
        if not re.fullmatch(r"[a-f0-9]{12}", self.id):
            raise ToolError("Invalid team run ID.")
        root_check(root)
        self.directory = state_path(root, "team", "runs", self.id)
        self.directory.mkdir(parents=True, exist_ok=True)

    def create(self, name, commit):
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
            raise ToolError("Invalid candidate name.")
        path = self.directory / name
        if path.exists() or path.is_symlink():
            raise ToolError("Candidate directory already exists.")
        commit = (
            git(self.root, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}")
            .decode()
            .strip()
        )
        filters = no_filters(self.root)
        with worktree_records(self.root):
            git(self.root, *filters, "worktree", "add", "--detach", str(path), commit)
        return path

    def remove(self, path):
        if path.parent != self.directory:
            raise ToolError("Not a managed candidate.")
        with worktree_records(self.root):
            git(self.root, "worktree", "remove", "--force", str(path))

    def save_patch(self, name, patch):
        """Write the bytes Git produced, so the file applies even when sources are not UTF-8."""
        target = self.directory / name
        target.write_bytes(patch_bytes(patch))
        return target

    def patch(self, path, baseline, *, details=False):
        """Diff a candidate worktree against its baseline.

        The returned text keeps undecodable bytes as surrogate escapes; use patch_bytes or
        save_patch for the exact patch and patch_text for display. With details, a patch
        that cannot be captured is reported as patch_error (patch is None) instead of
        raised, because the worker's own result must survive that limitation.
        """

        def diff(final):
            return git(
                path,
                "diff",
                "--binary",
                "--no-ext-diff",
                "--no-textconv",
                baseline,
                final,
                "--",
                *EXCLUDE,
                limit=float("inf"),
            )

        if not details:
            raw = diff(snapshot(path)[0])
            if len(raw) > PATCH_LIMIT:
                raise ToolError("Git workspace output exceeds the capture limit.")
            return raw.decode("utf-8", errors="surrogateescape")
        report = {
            "diff": "",
            "changed_files": [],
            "complete": False,
            "diff_truncated": False,
            "patch": None,
        }
        try:
            final, _ = snapshot(path)
            raw = diff(final)
            names = git(
                path,
                "diff",
                "--no-renames",
                "--name-only",
                "-z",
                baseline,
                final,
                "--",
                *EXCLUDE,
            )
        except (ToolError, OSError, ValueError) as exc:
            return report | {
                "patch_error": "The worker's changes could not be captured as a patch: "
                + str(exc)[:1000]
                + f" They remain in {path}."
            }
        # Evidence is shown and journaled as JSON, so it cannot carry undecodable bytes.
        shown = raw[:400_000].decode("utf-8", errors="replace")
        report |= {
            "diff": shown[:100_000],
            "changed_files": [
                name.decode("utf-8", errors="replace") for name in names.split(b"\0") if name
            ],
            "diff_truncated": len(raw) > 400_000 or len(shown) > 100_000,
        }
        if len(raw) > PATCH_LIMIT:
            return report | {
                "patch_error": f"The patch is {len(raw)} bytes, above the {PATCH_LIMIT}-byte "
                f"limit, so no patch file was saved. The changes remain in {path}."
            }
        return report | {"complete": True, "patch": raw.decode("utf-8", errors="surrogateescape")}
