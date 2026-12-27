from __future__ import annotations

import fnmatch
import re
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Literal

from smok.settings import ProjectSettings, Sandbox

if TYPE_CHECKING:
    from smok.tools.registry import PreparedTool


class TurnedDown:
    """A person's no, maybe with what to do instead. It is false, so any client reads it as one.

    A plain ``False`` is a no that nobody said, as when there was no one to ask.
    """

    def __init__(self, reason: str = ""):
        self.reason = reason

    def __bool__(self):
        return False


class Unanswered:
    """Nobody answered in time. It is false too, so nothing is done, but no person said no.

    Events carry it for the person. The model reads only that permission was denied: told
    that nobody answered, a local model repeated its requests and then said the work was done.
    Without ``asked``, nobody was asked, because an earlier request had been missed.
    """

    def __init__(self, asked: bool = True):
        self.asked = asked
        self.source = "no answer in time" if asked else "not asked, as nobody was there"

    def __bool__(self):
        return False


Approver = Callable[["PreparedTool"], Awaitable[bool | Literal["always"] | TurnedDown | Unanswered]]


def command_matches(command: str, pattern: str) -> bool:
    # Match argv, never a shell-program prefix. Even quoted operators use the approval path.
    if re.search(r"[;&|<>()$`\n\r]", command + pattern):
        return False
    try:
        args, patterns = shlex.split(command), shlex.split(pattern)
    except ValueError:
        return False
    return (
        bool(args)
        and len(args) == len(patterns)
        and all(fnmatch.fnmatchcase(arg, pat) for arg, pat in zip(args, patterns, strict=True))
    )


class PermissionPolicy:
    def __init__(self, settings: ProjectSettings, mode: str | None = None):
        self.settings = settings
        self.mode = mode or settings.permission_mode

    def allowed(self, request: PreparedTool) -> bool:
        if self.mode == "full-auto":
            return True
        if request.approval_key:
            return any(
                rule["tool"] == "extension" and rule.get("key") == request.approval_key
                for rule in self.settings.rules
            )
        name = request.call.name
        if self.mode == "auto-edit" and name in {"write_file", "edit_file"}:
            return True
        for rule in self.settings.rules:
            if name in {"write_file", "edit_file"} and rule["tool"] == "file_edit":
                assert request.write is not None
                path = str(request.write.resolved_path.relative_to(self.settings.root))
                matches = (
                    path == rule["path"]
                    if rule.get("match", "glob") == "exact"
                    else fnmatch.fnmatchcase(path, rule["path"])
                )
                # "Always allow this file" was not said about losing a function. A pattern
                # was written by hand, for runs with nobody to ask, and stands as it is.
                if matches and not (rule.get("match") == "exact" and request.removes):
                    return True
            elif name == "run_shell" and rule["tool"] == "run_shell":
                execution = request.sandbox or asdict(Sandbox())
                saved = rule.get("sandbox")
                # Older rules could have been approved under either backend.
                # Require re-approval rather than guessing their original boundary.
                if saved is None or saved != execution:
                    continue
                command = request.arguments["command"]
                if rule.get("match", "argv") == "exact":
                    if command == rule["command"]:
                        return True
                elif command_matches(command, rule["command"]):
                    return True
            elif request.server and rule["tool"] == "lsp":
                if list(request.server.command) == rule["command"]:
                    return True
        return False

    def asks_again(self, request: PreparedTool) -> bool:
        """The file is always allowed, and this change is asked about for what it removes."""
        if not request.write or request.approval_key or not request.removes:
            return False
        # A helper's request names a file in its own copy of the project.
        path = str(request.write.resolved_path.relative_to(request.workspace))
        return {"tool": "file_edit", "path": path, "match": "exact"} in self.settings.rules

    def remember(self, request: PreparedTool):
        if request.approval_key:
            rule = {"tool": "extension", "key": request.approval_key, "name": request.call.name}
        elif request.call.name in {"write_file", "edit_file"}:
            assert request.write is not None
            path = str(request.write.resolved_path.relative_to(self.settings.root))
            rule = {"tool": "file_edit", "path": path, "match": "exact"}
        elif request.call.name == "run_shell":
            rule = {
                "tool": "run_shell",
                "command": request.arguments["command"],
                "match": "exact",
                "sandbox": request.sandbox or asdict(Sandbox()),
            }
        elif request.server:
            rule = {"tool": "lsp", "command": list(request.server.command)}
        else:
            raise ValueError("This action does not support a saved approval.")
        self.settings.add_rule(rule)


async def deny(_request: PreparedTool) -> bool:
    return False


async def allow(_request: PreparedTool) -> bool:
    """Install only after explicit authorization by a client."""
    return True
