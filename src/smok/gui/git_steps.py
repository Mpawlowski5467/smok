"""Commit, push and pull request, each done only when a person approves it in Review.

Smok's own snapshots stay out of the user's Git setup. These steps are the user's: their
identity, hooks, signing and saved sign-in apply, as if they had typed the command. The
model cannot reach them. Every step names what was on screen (the commit it starts from,
the content of each file, the address it goes to) and is refused if that has changed.
"""

import asyncio
import contextlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from smok.process import capture
from smok.secrets import child_environment, secret_file
from smok.types import Event, Message, Text

MAX_FILES = 500
MAX_FILE = 50 * 1024 * 1024
MAX_DIFF = 400_000
MAX_LISTING = 8 * 1024 * 1024
MAX_COMMITS = 50
# Hooks may run a whole test suite, and a push may upload a lot.
STEP_SECONDS = 300
SIGN_IN = re.compile(r"could not read (Username|Password)|Permission denied|Authentication failed")
COMMIT_ID = r"^[a-f0-9]{40}([a-f0-9]{24})?$"
# What `git rev-parse --local-env-vars` lists, and what would change how paths are read.
REPOSITORY_VARIABLES = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CEILING_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CONFIG",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
}
# Reading must not run a hook, start a file watcher or take a lock from the user's Git.
READ = ("--no-optional-locks", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
UNFINISHED = {
    "MERGE_HEAD": "a merge",
    "CHERRY_PICK_HEAD": "a cherry-pick",
    "REVERT_HEAD": "a revert",
    "rebase-merge": "a rebase",
    "rebase-apply": "a rebase",
}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PickedFile(Body):
    path: str = Field(min_length=1, max_length=4096)
    id: str = Field(min_length=1, max_length=100)


class Commit(Body):
    head: str | None = Field(default=None, pattern=COMMIT_ID)
    branch: str | None = Field(default=None, max_length=200)
    new_branch: str | None = Field(default=None, min_length=1, max_length=200)
    files: list[PickedFile] = Field(min_length=1, max_length=MAX_FILES)
    message: str = Field(min_length=1, max_length=20_000)


class Push(Body):
    head: str = Field(pattern=COMMIT_ID)
    branch: str = Field(min_length=1, max_length=200)
    remote: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2000)


class PullRequest(Body):
    head: str = Field(pattern=COMMIT_ID)
    branch: str = Field(min_length=1, max_length=200)
    repository: str = Field(min_length=3, max_length=200)
    base: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=60_000)
    draft: bool = False


def environment(root, **extra):
    """The user's own Git setup, without model-provider keys and without any prompt."""
    env = {k: v for k, v in child_environment().items() if k not in REPOSITORY_VARIABLES}
    for parent in Path(root).parents:
        # A copy of the project is a plain folder inside it. Never find the outer repository.
        if parent.name == "branches" and parent.parent.name == ".smok":
            env["GIT_CEILING_DIRECTORIES"] = str(parent)
            break
    # Nobody could answer a question or close an editor here.
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_EDITOR=":",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
        NO_COLOR="1",
        # What Git says is matched, so it must not be translated. Hooks keep the encoding.
        LC_MESSAGES="C",
    )
    env.pop("LANGUAGE", None)
    if locale := env.pop("LC_ALL", None):
        env.update(LANG=locale, LC_CTYPE=locale)
    return {**env, **extra}


def said(result, limit=3000):
    """What a program printed, without a password that is part of an address."""
    raw = result.errors.strip() + b"\n" + result.output.strip()
    text = raw.decode("utf-8", errors="replace").strip()
    text = re.sub(r"(\w+://)[^/@\s]+@", r"\1", text)
    return text if len(text) <= limit else "…" + text[-limit:]


async def run(root, *argv, seconds=30, data=None, env=None, limit=MAX_LISTING):
    try:
        return await capture(
            list(argv),
            root,
            seconds=seconds,
            limit=limit,
            input_data=data,
            env=env or environment(root),
            separate=True,
        )
    except OSError as exc:
        raise ValueError(f"{argv[0]} could not start. Check that it is installed.") from exc


async def read(root, *args, data=None, env=None, limit=MAX_LISTING, check=True):
    """Output of a Git command that changes nothing, or None where it failed unchecked."""
    result = await run(root, "git", *READ, *args, data=data, env=env, limit=limit)
    if result.timed_out:
        raise ValueError("Git took too long to answer. Try again.")
    if result.code:
        if check:
            raise ValueError("Git could not read the project.\n\n" + said(result))
        return None
    return result.output


async def line(root, *args):
    raw = await read(root, *args, check=False)
    return raw.decode("utf-8", errors="replace").strip() if raw else ""


def literal(paths):
    """Paths as Git takes them from a list, so that `*` in a name is only a `*`."""
    return b"\0".join(b":(literal)" + os.fsencode(path) for path in paths) + b"\0"


FROM_LIST = ("--pathspec-from-file=-", "--pathspec-file-nul")


@contextlib.asynccontextmanager
async def candidate(root, head, paths):
    """An index that holds the last commit plus these files as they are on disk.

    Both it and the file contents it adds are in a temporary folder, so looking leaves
    nothing behind in the user's repository, least of all a file they never commit.
    """
    objects = Path(root, await line(root, "rev-parse", "--git-path", "objects"))
    with tempfile.TemporaryDirectory(prefix="smok-commit-") as directory:
        folder = Path(directory)
        (folder / "objects").mkdir()
        env = environment(
            root,
            GIT_INDEX_FILE=str(folder / "index"),
            GIT_OBJECT_DIRECTORY=str(folder / "objects"),
            GIT_ALTERNATE_OBJECT_DIRECTORIES=str(objects),
        )
        await read(root, "read-tree", head or "--empty", env=env)
        if paths:
            # Forced, because a file that Git lists as changed is not an ignored one.
            await read(root, "add", "-A", "-f", *FROM_LIST, data=literal(paths), env=env)
        yield env


async def staged(root, env):
    """What the candidate changes: path, kind of change, and an ID of the new content."""
    raw = await read(
        root,
        *("diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--relative"),
        env=env,
    )
    fields = raw.split(b"\0")
    names = {"A": "added", "D": "deleted"}
    for about, path in zip(fields[::2], fields[1::2], strict=False):
        _, mode, _, content, change = about.decode().split(" ")
        yield os.fsdecode(path), names.get(change[0], "changed"), f"{mode}:{content}"


def web_address(url):
    """`owner/name` on github.com for a remote's address, or nothing for any other host."""
    match = re.fullmatch(
        r"(?:(?:https?|ssh|git)://(?:[^/@]+@)?github\.com(?::\d+)?/|(?:[^/@:]+@)?github\.com:/?)"
        r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?",
        url,
        re.IGNORECASE,
    )
    return f"{match[1]}/{match[2]}" if match else None


def shown_address(url):
    return re.sub(r"(\w+://)[^/@\s]+@", r"\1", url)


async def remote_of(root, branch):
    """The remote `git push` would use, by Git's own order of settings."""
    names = (await line(root, "remote")).splitlines()
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        if branch and (name := await line(root, "config", "--get", key)) in names:
            return name
    return "origin" if "origin" in names else names[0] if len(names) == 1 else None


async def exists(root, ref):
    return bool(await line(root, "rev-parse", "--verify", "--quiet", ref))


async def default_branch(root, remote):
    if remote:
        name = await line(root, "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD")
        if name.startswith(remote + "/"):
            return name.removeprefix(remote + "/")
    for name in ("main", "master"):
        if await exists(root, f"refs/heads/{name}") or (
            remote and await exists(root, f"refs/remotes/{remote}/{name}")
        ):
            return name
    return None


async def commits(root, *revisions):
    raw = await line(
        root,
        *("log", "--no-show-signature", "--no-color", f"--max-count={MAX_COMMITS}"),
        *("--format=%H%x1f%s", *revisions, "--"),
    )
    rows = [row.split("\x1f", 1) for row in raw.split("\n") if "\x1f" in row]
    return [{"id": identifier, "subject": subject} for identifier, subject in rows]


async def count(root, *revisions):
    return int(await line(root, "rev-list", "--count", *revisions, "--") or 0)


def entries(raw, prefix):
    """Changed paths from `status --porcelain=v2 -z`, and what it says about the branch."""
    facts, rows = {}, {}
    for record in raw.split(b"\0"):
        kind = record[:1]
        if kind == b"#":
            _, name, value = os.fsdecode(record).split(" ", 2)
            facts[name] = value
            continue
        if kind not in b"1u?" or not record:
            continue
        parts = record.split(b" ", {b"1": 8, b"u": 10, b"?": 1}[kind])
        path = os.fsdecode(parts[-1])
        if not path.startswith(prefix):
            continue
        path = path.removeprefix(prefix)
        state = parts[1].decode() if kind != b"?" else "??"
        if ".smok" in Path(path).parts or path in rows or state == "AD":
            continue
        rows[path] = {
            "state": state,
            "conflict": kind == b"u",
            "submodule": kind != b"?" and parts[2][:1] == b"S",
        }
    return facts, rows


def is_text(path):
    try:
        path.encode()
    except UnicodeEncodeError:
        return False
    return True


def readable(diff):
    """Git's diff in the form of Smok's own: no index lines, and remarks in words."""
    lines, old, new, path, empty = [], 0, 0, "", False
    for row in diff.removesuffix("\n").split("\n"):
        if old > 0 or new > 0 or row.startswith("\\ "):
            # Inside a section every line is content, whatever it looks like.
            old -= row[:1] in ("-", " ")
            new -= row[:1] in ("+", " ")
            lines.append(row)
        elif section := re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", row):
            old, new = (int(size) if size is not None else 1 for size in section.groups())
            lines.append(row)
        elif row.startswith("diff --git a/"):
            if empty:
                lines.append(f"Empty file: {path}")
            # Without renames it is the same name twice.
            path = row[len("diff --git a/") :][: (len(row) - len("diff --git a/ b/")) // 2]
            empty = False
        elif row.startswith(("new file mode ", "deleted file mode ")):
            empty = True  # Unless some content follows.
        elif row.startswith(("--- ", "+++ ")):
            empty = False
            lines.append(row)
        elif row.startswith("Binary files "):
            empty = False
            lines.append(f"Binary file changed: {path}")
        elif row.startswith("new mode "):
            lines.append(f"File type or permissions changed: {path}")
    if empty:
        lines.append(f"Empty file: {path}")
    return "\n".join(lines) + "\n" if lines else ""


def obstacle(root, path, row):
    """Why this file cannot be part of a commit made here."""
    if row["conflict"]:
        return "It has a merge conflict."
    if row["submodule"] or path.endswith("/"):
        return "It is a repository of its own. Commit it in a terminal."
    try:
        info = (root / path).lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return "It can’t be read."
    if info.st_size > MAX_FILE:
        return "It is larger than 50 MB."
    if not (root / path).is_symlink() and not os.access(root / path, os.R_OK):
        return "It can’t be read."
    return None


async def look(root):
    """Everything the three steps show, read from the repository as it is now."""
    answer = await run(root, "git", *READ, "rev-parse", "--show-prefix")
    if answer.code or answer.timed_out:
        reason = said(answer)
        copied = "GIT_CEILING_DIRECTORIES" in environment(root)
        missing = "not a git repository" in reason.casefold() and not copied
        return {
            "state": "none" if missing or copied else "unreadable",
            "message": "This task works in a copy of the project, which is not a Git repository."
            if copied
            else "This project is not a Git repository yet."
            if missing
            else "Git could not open this project.\n\n" + reason,
            "can_initialize": missing,
        }
    prefix = os.fsdecode(answer.output).rstrip("\n")
    raw = await read(
        root,
        *("status", "--porcelain=v2", "-z", "--branch", "--no-renames", "-uall"),
        *("--ignore-submodules=none", "--", "."),
    )
    if len(raw) >= MAX_LISTING:
        raise ValueError("Too many files changed to list here. Commit them in a terminal.")
    facts, rows = entries(raw, prefix)
    head = facts.get("branch.oid", "(initial)")
    head = None if head == "(initial)" else head
    branch = facts.get("branch.head", "(detached)")
    branch = None if branch == "(detached)" else branch

    # A name that is not text could not be shown, nor sent back to choose the file.
    listed = sorted(path for path in rows if is_text(path))[:MAX_FILES]
    obstacles = {path: obstacle(root, path, rows[path]) for path in listed}
    async with candidate(root, head, [path for path in listed if not obstacles[path]]) as env:
        found = {path: (change, content) async for path, change, content in staged(root, env)}
        diff = await read(
            root,
            *("-c", "core.quotePath=false", "diff", "--cached", "--no-ext-diff", "--no-textconv"),
            *("--no-renames", "--no-color", "--relative", "--src-prefix=a/", "--dst-prefix=b/"),
            env=env,
            limit=MAX_DIFF,
        )
    cut = len(diff) >= MAX_DIFF
    if cut:
        diff = diff[: diff.rfind(b"\n") + 1]
    files = [
        {
            "path": path,
            "change": found[path][0] if path in found else "changed",
            "id": found[path][1] if path in found else None,
            # Its index entry differs from the file, so someone chose parts of it.
            "partly_staged": "." not in rows[path]["state"] and rows[path]["state"] != "??",
            "untracked": rows[path]["state"] == "??",
            "secret": any(secret_file(part) for part in Path(path).parts),
            **({"obstacle": obstacles[path]} if obstacles[path] else {}),
        }
        for path in listed
        # Git may list a file whose content is the same after all.
        if path in found or obstacles[path]
    ]

    git_directory = Path(await line(root, "rev-parse", "--absolute-git-dir"))
    top = Path(await line(root, "rev-parse", "--show-toplevel"))
    # Asked without READ, which would name its own empty place for hooks. A relative one
    # is meant from the top folder.
    found_hooks = await run(top, "git", "rev-parse", "--git-path", "hooks")
    hooks = Path(top, os.fsdecode(found_hooks.output).rstrip("\n"))
    remote = await remote_of(root, branch)
    default = await default_branch(root, remote)
    identity = await line(root, "var", "GIT_AUTHOR_IDENT")
    last = await commits(root, "-1", head) if head else []
    return {
        "state": "ready",
        "head": head,
        "branch": branch,
        "default_branch": default,
        "last_commit": last[0] if last else None,
        "author": re.sub(r"\s+\d+\s+[+-]\d{4}$", "", identity) or None,
        "unfinished": next(
            (words for name, words in UNFINISHED.items() if (git_directory / name).exists()), None
        ),
        "files": files,
        "more_files": len(rows) - len(listed),
        "diff": readable(diff.decode("utf-8", errors="replace")),
        "diff_truncated": cut,
        "hooks": [
            name
            for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "pre-push")
            if os.access(hooks / name, os.X_OK)
        ],
        "remote": await destination(root, remote, branch, head, default),
    }


async def destination(root, remote, branch, head, default):
    """Where a push goes and what it would send."""
    if not remote:
        several = await line(root, "remote")
        return {"name": None, "several": bool(several)}
    addresses = (await line(root, "remote", "get-url", "--push", "--all", remote)).splitlines()
    address = addresses[0] if addresses else ""
    where = {
        "name": remote,
        "url": shown_address(address),
        "repository": web_address(address),
        "addresses": len(addresses),
    }
    if not branch or not head:
        return where
    ref = f"refs/remotes/{remote}/{branch}"
    there = await exists(root, ref)
    waiting = (f"{ref}..{head}",) if there else (head, "--not", f"--remotes={remote}")
    base = f"refs/remotes/{remote}/{default}"
    own = default and default != branch and await exists(root, base)
    return {
        **where,
        "exists": there,
        "ahead": await count(root, *waiting),
        "behind": await count(root, f"{head}..{ref}") if there else 0,
        "commits": await commits(root, *waiting),
        # What a pull request into the main branch would hold.
        "branch_commits": await commits(root, f"{base}..{head}") if own else [],
    }


async def ready(root):
    view = await look(root)
    if view["state"] != "ready":
        raise ValueError(view["message"])
    return view


async def valid_branch(root, name):
    result = await run(root, "git", *READ, "check-ref-format", "--branch", name)
    # The command also expands `@{-1}`, which is not a name.
    if result.code or os.fsdecode(result.output).strip() != name or name == "HEAD":
        raise ValueError(f"“{name}” can’t be the name of a branch.")


async def commit(root, body):
    message = body.message.strip()
    if not message or "\0" in message:
        raise ValueError("Write a message for the commit.")
    view = await ready(root)
    if view["unfinished"]:
        raise ValueError(f"Finish {view['unfinished']} in a terminal first.")
    if view["head"] != body.head or view["branch"] != body.branch:
        raise ValueError("The branch changed since you looked. Look again, then commit.")
    current = {row["path"]: row for row in view["files"]}
    paths = [item.path for item in body.files]
    if len(set(paths)) != len(paths):
        raise ValueError("Choose each file once.")
    for item in body.files:
        row = current.get(item.path)
        if row and row.get("obstacle"):
            raise ValueError(f"{item.path} can’t be committed here. {row['obstacle']}")
        if not row or row["id"] != item.id:
            raise ValueError(f"{item.path} changed since you looked. Look again, then commit.")
    if body.new_branch:
        if not view["head"]:
            raise ValueError("Make the first commit on the current branch.")
        await valid_branch(root, body.new_branch)
        if await exists(root, f"refs/heads/{body.new_branch}"):
            raise ValueError(f"There is already a branch named {body.new_branch}.")
    elif not body.branch:
        raise ValueError("No branch is checked out. Commit on a new branch.")

    async with candidate(root, view["head"], paths) as env:
        # The files were read again for this, so they are compared again. What Git reads
        # after that is compared with it once the commit is made.
        again = {path: content async for path, _, content in staged(root, env)}
        for item in body.files:
            if again.get(item.path) != item.id:
                raise ValueError(f"{item.path} changed since you looked. Look again, then commit.")
        expected = (await read(root, "write-tree", env=env)).decode().strip()
        # Git commits only paths it has heard of, so a new file is announced first.
        unknown = [path for path in paths if current[path]["untracked"]]
        try:
            if body.new_branch:
                await change(root, "switch", "--quiet", "--no-track", "-c", body.new_branch)
            if unknown:
                await change(root, "add", "-N", "-f", *FROM_LIST, data=literal(unknown))
            # Only these files. Anything else that is staged stays staged.
            result = await run(
                root,
                *("git", "-c", "core.fsmonitor=false", "commit", "--quiet", "--only"),
                *("--cleanup=whitespace", "--message=" + message, *FROM_LIST),
                seconds=STEP_SECONDS,
                data=literal(paths),
            )
            made = await line(root, "rev-parse", "--verify", "--quiet", "HEAD")
            if not made or made == view["head"]:
                raise ValueError(
                    (
                        "Git did not finish within five minutes, so nothing was committed. It may "
                        "be waiting for a passphrase, or a commit hook is slow."
                        if result.timed_out
                        else "Git did not make the commit. It said:"
                    )
                    + "\n\n"
                    + said(result)
                )
        except BaseException as exc:
            # A commit that was made stays, also when stopped. Anything less is taken back.
            undone = await asyncio.shield(take_back(root, view, body.new_branch, unknown))
            if undone or not isinstance(exc, asyncio.CancelledError):
                raise
        # The step is done from here on. Stopping now is too late, and it must be recorded.
        reading = asyncio.ensure_future(outcome(root, expected, env))
        while not reading.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(reading)
        made, differs = reading.result()
    return {
        "step": "commit",
        "commit": made,
        "subject": message.splitlines()[0][:200],
        "branch": body.new_branch or body.branch,
        "new_branch": bool(body.new_branch),
        "files": len(paths),
        # A commit hook may format files or add some, and a file may be saved meanwhile.
        "differs": differs[:20],
    }


async def outcome(root, expected, env):
    """The commit that was made, and the files in it that are not what was expected."""
    made = await line(root, "rev-parse", "HEAD")
    tree = await line(root, "rev-parse", "HEAD^{tree}")
    if tree == expected:
        return made, []
    raw = await read(root, "diff", "--name-only", "-z", "--relative", expected, tree, env=env)
    return made, [name.decode("utf-8", "replace") for name in raw.split(b"\0") if name]


async def change(root, *args, data=None):
    """A small, quick change to the repository that runs none of the user's hooks."""
    result = await run(root, "git", *READ, *args, data=data)
    if result.code or result.timed_out:
        raise ValueError("Git could not prepare the commit. It said:\n\n" + said(result))


async def take_back(root, before, new_branch, unknown):
    """Leave the branch and the index as they were. False if the commit was made after all."""
    if (await line(root, "rev-parse", "--verify", "--quiet", "HEAD") or None) != before["head"]:
        return False
    if unknown:
        await run(
            root,
            *("git", *READ, "rm", "--cached", "--quiet", "-f", "--ignore-unmatch", *FROM_LIST),
            data=literal(unknown),
        )
    if new_branch and await line(root, "symbolic-ref", "--short", "-q", "HEAD") == new_branch:
        back = [before["branch"]] if before["branch"] else ["--detach", before["head"]]
        await run(root, "git", *READ, "switch", "--quiet", *back)
        await run(root, "git", *READ, "branch", "--quiet", "-D", new_branch)
    return True


async def push(root, body):
    view = await ready(root)
    remote = view["remote"]
    if (view["head"], view["branch"]) != (body.head, body.branch):
        raise ValueError("There are other commits now than when you looked. Look again, then push.")
    if (remote["name"], remote.get("url")) != (body.remote, body.url):
        raise ValueError("The address to push to changed. Look again, then push.")
    if remote["behind"]:
        raise ValueError(
            f"{body.branch} on {body.remote} has commits that are not here. "
            "Pull them in a terminal first."
        )
    ref = f"refs/remotes/{body.remote}/{body.branch}"
    # The commit itself, not whatever the branch may point at by the time Git gets to it.
    result = await run(
        root,
        *("git", "-c", "core.fsmonitor=false", "push", "--porcelain", "--no-follow-tags"),
        *("--", body.remote, f"{body.head}:refs/heads/{body.branch}"),
        seconds=STEP_SECONDS,
    )
    # A push can arrive although a helper that Git started keeps running after it.
    if (result.code or result.timed_out) and await line(root, "rev-parse", "-q", ref) != body.head:
        output = said(result)
        if re.search(r"\((fetch first|non-fast-forward)\)", output):
            reason = (
                f"{body.branch} on {body.remote} has commits that are not here. "
                "Pull them in a terminal, then push again. It said:"
            )
        elif result.timed_out:
            reason = (
                "The push did not finish within five minutes. It may be waiting for a sign-in "
                "or a passphrase. Push once in a terminal, then try again here."
            )
        elif SIGN_IN.search(output):
            reason = (
                "Git could not sign in. Push once in a terminal, so that it saves your sign-in, "
                "then try again here. It said:"
            )
        else:
            reason = "Git did not push. It said:"
        raise ValueError(reason + "\n\n" + output)
    if not await line(root, "config", "--get", f"branch.{body.branch}.merge"):
        # As `git push -u` does. Without it the push still counts.
        await run(
            root,
            *("git", *READ, "branch", "--quiet"),
            f"--set-upstream-to={body.remote}/{body.branch}",
            body.branch,
        )
    return {
        "step": "push",
        "commit": body.head,
        "commits": remote["ahead"],
        "branch": body.branch,
        "remote": body.remote,
        "repository": remote["repository"] or remote["url"],
        "new_branch": not remote["exists"],
    }


class SignedOut(ValueError):
    pass


async def github(root, path, payload=None):
    """One request through GitHub's own command-line tool, which holds the sign-in."""
    result = await run(
        root,
        *("gh", "api", "--hostname", "github.com", path),
        *(("--method", "POST", "--input", "-") if payload is not None else ()),
        seconds=60,
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    if result.timed_out:
        raise ValueError("GitHub did not answer within a minute. Try again.")
    try:
        value = json.loads(result.output)
    except ValueError:
        value = None
    if not result.code and value is not None:
        return value
    if result.code == 4 or b"HTTP 401" in result.errors:
        raise SignedOut("The GitHub command-line tool is not signed in.")
    if isinstance(value, dict) and isinstance(value.get("message"), str):
        details = [
            item["message"]
            for item in value.get("errors") or []
            if isinstance(item, dict) and isinstance(item.get("message"), str)
        ]
        raise ValueError("GitHub said: " + ". ".join([value["message"].rstrip("."), *details]))
    raise ValueError("GitHub could not be asked.\n\n" + said(result))


def summary(row):
    return {key: row.get(key) for key in ("number", "title", "draft")} | {"url": row["html_url"]}


async def pull_request(root, view=None):
    """Whether a pull request can be opened for this branch, and where it would go."""
    view = view or await ready(root)
    remote, branch = view["remote"], view["branch"]
    repository = remote.get("repository")
    if not repository:
        return {
            "state": "unsupported",
            "message": "Smok opens pull requests on github.com only."
            if remote["name"]
            else "There is no remote repository to open one in.",
        }
    if not branch or not remote["exists"]:
        return {"state": "unpushed", "message": "Push the branch first."}
    # GitHub fills in the rest of the form there, also for a fork.
    by_hand = f"https://github.com/{repository}/pull/new/{quote(branch, safe='')}"
    if not shutil.which("gh"):
        return {
            "state": "by_hand",
            "message": "To open it from here, install GitHub’s command-line tool (gh) and sign in.",
            "url": by_hand,
        }
    try:
        about = await github(root, f"repos/{repository}")
        # From a fork, a pull request usually goes to the repository it was made from.
        targets = [about["parent"]] if about.get("parent") else []
        if about["default_branch"] != branch:
            targets.append(about)
        if not targets:
            return {
                "state": "default",
                "message": f"Pull requests go into {branch}. Commit on another branch to open one.",
            }
        owner = about["owner"]["login"]
        for target in targets:
            found = await github(
                root,
                f"repos/{target['full_name']}/pulls?state=open&per_page=1"
                f"&head={quote(owner, safe='')}:{quote(branch, safe='')}",
            )
            if found:
                return {
                    "state": "open",
                    "repository": target["full_name"],
                    "pull_request": summary(found[0]),
                }
    except SignedOut as exc:
        return {
            "state": "by_hand",
            "message": f"{exc} Run “gh auth login” in a terminal to open it from here.",
            "url": by_hand,
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("GitHub gave an answer that Smok does not understand.") from exc
    return {
        "state": "ready",
        "owner": owner,
        "targets": [
            {
                "repository": row["full_name"],
                "base": row["default_branch"],
                "private": row["private"],
            }
            for row in targets
        ],
        "url": by_hand,
    }


async def open_pull_request(root, body):
    title = body.title.strip()
    if not title:
        raise ValueError("Write a title for the pull request.")
    view = await ready(root)
    if (view["head"], view["branch"]) != (body.head, body.branch):
        raise ValueError("There are other commits now than when you looked. Look again first.")
    if view["remote"].get("ahead"):
        raise ValueError("Push the latest commits first.")
    place = await pull_request(root, view)
    if place["state"] == "open":
        raise ValueError(f"There is already a pull request: {place['pull_request']['url']}")
    if place["state"] != "ready":
        raise ValueError(place["message"])
    if body.repository not in {row["repository"] for row in place["targets"]}:
        raise ValueError("The repository to open it in changed. Look again first.")
    await valid_branch(root, body.base)
    if body.repository == view["remote"]["repository"] and body.base == body.branch:
        raise ValueError("A branch can’t be merged into itself.")
    made = await github(
        root,
        f"repos/{body.repository}/pulls",
        {
            "title": title,
            "body": body.body,
            "head": f"{place['owner']}:{body.branch}",
            "base": body.base,
            "draft": body.draft,
        },
    )
    if not isinstance(made, dict) or not made.get("html_url"):
        raise ValueError("GitHub gave an answer that Smok does not understand. Look on GitHub.")
    return {"step": "pull_request", "repository": body.repository, **summary(made)}


STEPS = {"commit": commit, "push": push, "pull_request": open_pull_request}
DOING = {
    "commit": "Git is still making a commit.",
    "push": "Git is still pushing.",
    "pull_request": "The pull request is still being opened.",
}


def told(result):
    """One line for the model, which would otherwise not know why the branch moved."""
    if result["step"] == "commit":
        files = "1 file" if result["files"] == 1 else f"{result['files']} files"
        where = "the new branch " if result["new_branch"] else ""
        return (
            f"The user committed {files} as {result['commit'][:10]} on {where}{result['branch']}."
        )

    if result["step"] == "push":
        return f"The user pushed {result['branch']} to {result['remote']}."
    return f"The user opened a pull request: {result['url']}"


class GitSteps:
    """Runs one step at a time for each folder, and keeps edits out while it commits."""

    def __init__(self, service):
        self.service = service
        self.running = {}

    async def run(self, identifier, step, body):
        service = self.service
        async with service.operation_lock:
            session = service.owned(identifier)
            root = session.root
            if root in self.running:
                raise ValueError(DOING[self.running[root][0]] + " Wait for it, or stop it.")
            service.require_idle(root)
            task = asyncio.create_task(STEPS[step](root, body))
            self.running[root] = (step, task)
            if step == "commit":
                # A push sends a commit that exists. A commit reads the files themselves.
                service.committing.add(root)
        task.add_done_callback(lambda _task: self.finished(session, root, step, _task))
        try:
            # The page may be reloaded meanwhile. That must not cut the step off.
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.cancelled():
                raise
            raise ValueError(
                "Stopped. Nothing was committed."
                if step == "commit"
                else "Stopped. Look on the remote whether it arrived."
            ) from None

    def finished(self, session, root, step, task):
        self.running.pop(root, None)
        self.service.committing.discard(root)
        self.service.signatures = {}
        if task.cancelled() or task.exception():
            return
        result = task.result()
        with contextlib.suppress(OSError, ValueError):
            session.emit(Event("git_step", result))
            if not session.busy:
                session.agent.messages.append(Message("user", [Text(told(result))]))
                session.agent.save()
                session.invalidate_previews()

    async def stop(self, identifier):
        root = self.service.owned(identifier).root
        if root in self.running:
            task = self.running[root][1]
            task.cancel()
            await asyncio.wait([task])

    async def close(self):
        tasks = [task for _, task in self.running.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)


def attach_git_steps(app, service):
    steps = service.git_steps = GitSteps(service)

    def folder(identifier):
        if identifier in service.sessions:
            return service.sessions[identifier].root
        # Also for a task that is only watched here: looking changes nothing.
        return Path(service.view(identifier)["workspace"])

    @app.get("/api/sessions/{identifier}/git")
    async def git_view(identifier: str):
        return await look(folder(identifier))

    @app.get("/api/sessions/{identifier}/git/pull-request")
    async def pull_request_view(identifier: str):
        return await pull_request(folder(identifier))

    @app.post("/api/sessions/{identifier}/git/commit")
    async def git_commit(identifier: str, body: Commit):
        return await steps.run(identifier, "commit", body)

    @app.post("/api/sessions/{identifier}/git/push")
    async def git_push(identifier: str, body: Push):
        return await steps.run(identifier, "push", body)

    @app.post("/api/sessions/{identifier}/git/pull-request")
    async def git_pull_request(identifier: str, body: PullRequest):
        return await steps.run(identifier, "pull_request", body)

    @app.post("/api/sessions/{identifier}/git/stop")
    async def git_stop(identifier: str):
        await steps.stop(identifier)
        return {"stopped": True}
