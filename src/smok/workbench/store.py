"""Revision-checked project work. Commands are recorded, never replayed here."""

import copy
import fcntl
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from smok.evidence import valid_signature
from smok.required_checks import validate_checks
from smok.state import state_path, write_json
from smok.workbench.outcomes import SUCCESSFUL, UNSUCCESSFUL, outcome
from smok.workbench.packets import allowed_path, packet

MAX_STATE = 8_000_000
STATUSES = (
    {"planned", "running", "blocked", "needs_review", "measured", "preview"}
    | SUCCESSFUL
    | UNSUCCESSFUL
)
COLLECTIONS = (
    "tasks",
    "decisions",
    "promises",
    "consumers",
    "annotations",
    "outcomes",
    "experiments",
)


def _now():
    return datetime.now(UTC).isoformat()


def _text(value, label, limit=4000, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"{label} must be {'at most' if empty else '1 to'} {limit} characters.")
    return value.strip()


def _strings(value, label, *, limit=100, size=4000):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{label} must be a list of at most {limit} items.")
    return [_text(item, label, size) for item in value]


def _fields(data, allowed, required=()):
    if not isinstance(data, dict) or set(data) - set(allowed) or not set(required) <= data.keys():
        raise ValueError("Invalid or missing workbench fields.")


def _initial():
    return {
        "version": 1,
        "revision": 0,
        "scope": {"level": "small_repair", "constraints": [], "enforcement": "prompt_guidance"},
        **{name: [] for name in COLLECTIONS},
    }


def _item(state, collection, identifier):
    if not isinstance(identifier, str):
        raise ValueError("A workbench item ID is required.")
    result = next((item for item in state[collection] if item["id"] == identifier), None)
    if result is None:
        raise ValueError(f"Unknown {collection} item.")
    return result


def _evict(state, collection, keep=()):
    """Drop the oldest item that has ended and that nothing links to, if there is one."""
    if collection == "experiments":
        return bool(state[collection] and state[collection].pop(0))
    if collection != "tasks":
        return False
    linked = {identifier for task in state["tasks"] for identifier in task["dependencies"]}
    linked.update(row.get("task_id") for name in COLLECTIONS for row in state[name])
    linked.update(keep)
    done = SUCCESSFUL | {"cancelled"}
    # What went well goes first. Work that has not ended is never dropped.
    for statuses in (done, STATUSES - done - {"planned", "blocked", "running"}):
        for task in state["tasks"]:
            if task["status"] in statuses and task["id"] not in linked:
                state["tasks"].remove(task)
                return True
    return False


def _append(state, collection, data, keep=()):
    if len(state[collection]) >= (500 if collection == "tasks" else 200) and not _evict(
        state, collection, keep
    ):
        raise ValueError(f"The {collection} limit is reached. Remove older items first.")
    item = {"id": uuid4().hex, "created_at": _now(), **data}
    state[collection].append(item)
    return item


class Workbench:
    def __init__(self, root, *, background_running=None):
        self.root = Path(root).resolve(strict=True)
        self.background_running = background_running
        if not self.root.is_dir():
            raise ValueError("Workspace must be a directory.")
        self.owner_id = uuid4().hex
        self.owner_started_at = _now()
        self._owner_descriptor = None

    def _claim_owner(self):
        if self._owner_descriptor is None:
            path = state_path(self.root, "workbench", "owners", self.owner_id + ".lock")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                os.close(descriptor)
                raise
            self._owner_descriptor = descriptor

    def close(self):
        """Release the ownership lease after actions have stopped."""
        if self._owner_descriptor is not None:
            os.close(self._owner_descriptor)
            self._owner_descriptor = None

    def _live_owner(self, task):
        identifier = task.get("owner_id", "")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            return False
        path = state_path(self.root, "workbench", "owners", identifier + ".lock")
        try:
            descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                return True
        finally:
            os.close(descriptor)

    def _path(self):
        return state_path(self.root, "workbench", "state.json")

    def snapshot(self):
        path = self._path()
        if not path.exists():
            return _initial()
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_STATE + 1)
            if len(raw) > MAX_STATE:
                raise ValueError("Workbench exceeds its size limit.")
            state = json.loads(raw)
            if (
                not isinstance(state, dict)
                or state.get("version") != 1
                or type(state.get("revision")) is not int
                or state["revision"] < 0
                or not isinstance(state.get("scope"), dict)
                or any(not isinstance(state.get(name), list) for name in COLLECTIONS)
            ):
                raise ValueError("Invalid saved workbench.")
            for name in COLLECTIONS:
                identifiers = [item["id"] for item in state[name]]
                if any(not isinstance(i, str) for i in identifiers) or len(set(identifiers)) != len(
                    identifiers
                ):
                    raise ValueError("Invalid saved workbench item IDs.")
            return state
        except (OSError, UnicodeError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError(
                "Saved workbench could not be read. Inspect local state before retrying."
            ) from exc

    def _change(self, callback, revision=None):
        if revision is not None and (type(revision) is not int or revision < 0):
            raise ValueError("Invalid workbench revision.")
        descriptor = None
        try:
            path = self._path()
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(
                state_path(self.root, "workbench", "state.lock"),
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
            )
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            state = self.snapshot()
            if revision is not None and state["revision"] != revision:
                raise ValueError("This changed in another window. Look at it again, then save.")
            previous = copy.deepcopy(state)
            result = callback(state)
            if state != previous:
                state["revision"] += 1
                while len(json.dumps(state).encode()) > MAX_STATE:
                    if _evict(state, "experiments") or _evict(state, "tasks"):
                        continue
                    raise ValueError("Workbench exceeds its size limit. Remove older items first.")
                write_json(self._path(), state)
            return state, result
        except OSError as exc:
            raise ValueError("Workbench could not be saved. Check local disk access.") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _steps(self, value):
        if not isinstance(value, list) or len(value) > 100:
            raise ValueError("Use at most 100 task steps.")
        steps = []
        for raw in value:
            item = {"title": raw} if isinstance(raw, str) else raw
            _fields(item, {"id", "title", "status"}, {"title"})
            status = item.get("status", "planned")
            if not isinstance(status, str) or status not in STATUSES:
                raise ValueError("Invalid step status.")
            steps.append(
                {
                    "id": _text(item.get("id", uuid4().hex), "Step ID", 80),
                    "title": _text(item["title"], "Step title", 1000),
                    "status": status,
                }
            )
        if len({s["id"] for s in steps}) != len(steps):
            raise ValueError("Step IDs must be unique.")
        return steps

    def _dependencies(self, state, task):
        for dependency in task["dependencies"]:
            _item(state, "tasks", dependency)
        visiting, visited = set(), set()

        def visit(identifier):
            if identifier in visiting:
                raise ValueError("Task dependencies must not contain a cycle.")
            if identifier in visited:
                return
            visiting.add(identifier)
            for dependency in _item(state, "tasks", identifier)["dependencies"]:
                visit(dependency)
            visiting.remove(identifier)
            visited.add(identifier)

        for item in state["tasks"]:
            visit(item["id"])

    def _verification_current(self, task):
        from smok.workbench.lab import evidence_current

        if task.get("required_checks") and self.background_running and self.background_running():
            return False
        return evidence_current(
            self.root, {"evidence": (task.get("receipt") or {}).get("verification", {})}
        )["current"]

    def task_checks(self, task_id):
        task = _item(self.snapshot(), "tasks", task_id)
        return list(validate_checks(task.get("required_checks", [])))

    def _ready(self, state, task):
        pending = [
            _item(state, "tasks", dependency)["title"]
            for dependency in task["dependencies"]
            if _item(state, "tasks", dependency)["status"] not in SUCCESSFUL
        ]
        if pending:
            raise ValueError("Complete task dependencies first: " + ", ".join(pending)[:1000])
        for identifier in task["dependencies"]:
            dependency = _item(state, "tasks", identifier)
            if dependency["status"] == "verified" and not self._verification_current(dependency):
                raise ValueError(
                    "Dependency verification is stale. Rerun its check: "
                    + dependency["title"][:1000]
                )

    def mutate(self, operation, data, revision=None):
        if not isinstance(operation, str):
            raise ValueError("A workbench operation name is required.")

        def change(state):
            if operation in {"create_task", "update_task"}:
                _fields(
                    data,
                    {"id", "title", "status", "dependencies", "steps"},
                    {"title"} if operation == "create_task" else {"id"},
                )
                if operation == "create_task":
                    task = _append(
                        state,
                        "tasks",
                        {
                            "title": _text(data["title"], "Task title", 4000),
                            "status": "planned",
                            "dependencies": [],
                            "steps": [],
                            "activity": [],
                            "suggestions": [],
                            "attempts": [],
                            "updated_at": _now(),
                        },
                        keep=_strings(
                            data.get("dependencies", []), "Dependencies", limit=100, size=80
                        ),
                    )
                else:
                    task = _item(state, "tasks", data["id"])
                    if task["status"] == "running":
                        raise ValueError("Stop the running task before editing its plan.")
                if "title" in data:
                    task["title"] = _text(data["title"], "Task title", 4000)
                if "dependencies" in data:
                    task["dependencies"] = list(
                        dict.fromkeys(
                            _strings(data["dependencies"], "Dependencies", limit=100, size=80)
                        )
                    )
                if "steps" in data:
                    task["steps"] = self._steps(data["steps"])
                if "status" in data:
                    if not isinstance(data["status"], str) or data["status"] not in STATUSES - {
                        "running",
                        "verified",
                    }:
                        raise ValueError("Choose a valid task status; run the task to start it.")
                    task["status"] = data["status"]
                self._dependencies(state, task)
                if task["status"] in SUCCESSFUL:
                    self._ready(state, task)
                task["updated_at"] = _now()
            elif operation == "set_scope":
                _fields(data, {"level", "constraints"}, {"level"})
                if not isinstance(data["level"], str) or data["level"] not in {
                    "small_repair",
                    "cleanup",
                    "redesign",
                }:
                    raise ValueError("Choose small_repair, cleanup, or redesign.")
                state["scope"] = {
                    "level": data["level"],
                    "constraints": _strings(data.get("constraints", []), "Constraints", limit=30),
                    "enforcement": "prompt_guidance",
                }
            elif operation == "add_decision":
                _fields(
                    data, {"title", "options", "task_id", "reason", "source"}, {"title", "options"}
                )
                options = _strings(data["options"], "Decision options", limit=12, size=2000)
                if not 2 <= len(set(options)) == len(options):
                    raise ValueError("Use two to twelve distinct decision options.")
                _append(
                    state,
                    "decisions",
                    {
                        "title": _text(data["title"], "Decision title"),
                        "options": options,
                        "resolution": None,
                        **self._task_link(state, data),
                        "reason": _text(data.get("reason", ""), "Decision reason", empty=True),
                        "source": "model" if data.get("source") == "model" else "user",
                    },
                )
            elif operation == "resolve_decision":
                _fields(data, {"id", "resolution"}, {"id", "resolution"})
                item = _item(state, "decisions", data["id"])
                if data["resolution"] is not None and data["resolution"] not in item["options"]:
                    raise ValueError("Choose one of the recorded options.")
                item["resolution"] = data["resolution"]
            elif operation in {"add_promise", "update_promise"}:
                _fields(
                    data,
                    {"id", "title", "check", "approved"},
                    {"title", "check"} if operation == "add_promise" else {"id"},
                )
                item = (
                    _append(state, "promises", {"approved": False})
                    if operation == "add_promise"
                    else _item(state, "promises", data["id"])
                )
                # Editing the promise or its executable check invalidates previous approval.
                if any(key in data and data[key] != item.get(key) for key in ("title", "check")):
                    item["approved"] = False
                for key in ("title", "check"):
                    if key in data:
                        item[key] = _text(data[key], "Promise " + key)
                if "approved" in data:
                    if type(data["approved"]) is not bool:
                        raise ValueError("Promise approval must be a checkbox value.")
                    item["approved"] = data["approved"]
            elif operation in {"add_consumer", "update_consumer"}:
                _fields(
                    data,
                    {"id", "name", "path", "check"},
                    {"name", "path", "check"} if operation == "add_consumer" else {"id"},
                )
                item = (
                    _append(state, "consumers", {})
                    if operation == "add_consumer"
                    else _item(state, "consumers", data["id"])
                )
                for key in ("name", "path", "check"):
                    if key in data:
                        item[key] = _text(data[key], "Consumer " + key)
                allowed_path(self.root, item["path"], directory=True)
            elif operation == "add_annotation":
                _fields(data, {"text", "kind", "task_id", "path"}, {"text"})
                kind = data.get("kind", "note")
                if not isinstance(kind, str) or kind not in {"note", "memory", "budget"}:
                    raise ValueError("Invalid annotation kind.")
                item = {
                    "text": _text(data["text"], "Annotation", 12_000),
                    "kind": kind,
                    **self._task_link(state, data),
                }
                if data.get("path"):
                    allowed_path(self.root, data["path"])
                    item["path"] = data["path"]
                _append(state, "annotations", item)
            elif operation == "add_outcome":
                _fields(data, {"title", "task_id", "paths", "checks", "source"}, {"title"})
                paths = _strings(data.get("paths", []), "Outcome paths", limit=100, size=1000)
                for path in paths:
                    allowed_path(self.root, path)
                _append(
                    state,
                    "outcomes",
                    {
                        "title": _text(data["title"], "Outcome title"),
                        "paths": paths,
                        "checks": _strings(data.get("checks", []), "Outcome checks", limit=30),
                        **self._task_link(state, data),
                        "attribution": "model_proposed"
                        if data.get("source") == "model"
                        else "user_grouped",
                    },
                )
            elif operation == "record_experiment":
                _fields(data, {"kind", "result", "title"}, {"kind", "result"})
                if (
                    not isinstance(data["result"], dict)
                    or len(json.dumps(data["result"])) > 250_000
                ):
                    raise ValueError("Experiment result must be a bounded object.")
                _append(
                    state,
                    "experiments",
                    {
                        "kind": _text(data["kind"], "Experiment kind", 80),
                        "title": _text(data.get("title", data["kind"]), "Experiment title", 1000),
                        "result": copy.deepcopy(data["result"]),
                    },
                )
            elif operation == "delete_item":
                _fields(data, {"collection", "id"}, {"collection", "id"})
                collection = data["collection"]
                if collection not in COLLECTIONS:
                    raise ValueError("Invalid workbench collection.")
                item = _item(state, collection, data["id"])
                if collection == "tasks" and (
                    item["status"] == "running"
                    or any(item["id"] in task["dependencies"] for task in state["tasks"])
                    or any(
                        row.get("task_id") == item["id"]
                        for name in COLLECTIONS
                        for row in state[name]
                    )
                ):
                    raise ValueError("Remove task links and stop its run before deleting it.")
                state[collection].remove(item)
            else:
                raise ValueError("Unknown workbench operation.")

        return self._change(change, revision)[0]

    @staticmethod
    def _task_link(state, data):
        if not data.get("task_id"):
            return {}
        return {"task_id": _item(state, "tasks", data["task_id"])["id"]}

    def start(self, session_id, action, data):
        _text(session_id, "Session ID", 200)
        _text(action, "Action", 80)
        if not isinstance(data, dict):
            raise ValueError("Action data must be an object.")
        self._claim_owner()

        def change(state):
            if data.get("task_id"):
                task = _item(state, "tasks", data["task_id"])
                if action == "prompt" and task.get("required_checks", []) != data.get(
                    "required_checks", []
                ):
                    raise ValueError("The task's required checks changed. Refresh and retry.")
                if task["status"] in {"completed", "running"} or (
                    task["status"] == "verified" and self._verification_current(task)
                ):
                    raise ValueError("This task is running or already completed.")
            else:
                title = data.get("prompt") or data.get("task") or data.get("name") or action
                task = _append(
                    state,
                    "tasks",
                    {
                        "title": _text(title, "Task title", 100_000)[:4000],
                        "status": "planned",
                        "dependencies": [],
                        "steps": [],
                        "activity": [],
                        "suggestions": [],
                        "attempts": [],
                        **(
                            {"required_checks": list(validate_checks(data["required_checks"]))}
                            if action == "prompt" and data.get("required_checks")
                            else {}
                        ),
                    },
                )
            self._ready(state, task)
            task.update(
                status="running",
                session_id=session_id,
                action=action,
                updated_at=_now(),
                owner_id=self.owner_id,
                owner_pid=os.getpid(),
                owner_started_at=self.owner_started_at,
            )
            task["receipt"] = None
            task.pop("last_error", None)
            task.pop("completion", None)
            task["attempts"] = (
                task.get("attempts", [])
                + [
                    {
                        "started_at": _now(),
                        "session_id": session_id,
                        "action": action,
                    }
                ]
            )[-30:]
            return task["id"]

        return self._change(change)[1]

    def observe(self, task_id, event):
        kind = event.type if hasattr(event, "type") else event.get("type")
        data = event.data if hasattr(event, "data") else event.get("data", {})
        if kind not in {
            "tool_call",
            "tool_result",
            "error",
            "checkpoint_finished",
            "turn_finished",
            "todos_updated",
        }:
            return []
        new_suggestions = []

        def suggest(task, kind, message):
            if any(item["kind"] == kind for item in task["suggestions"]):
                return
            item = {"kind": kind, "message": message, "automatic_action": False}
            task["suggestions"].append(item)
            new_suggestions.append(item)

        def change(state):
            task = _item(state, "tasks", task_id)
            if kind == "tool_call":
                arguments = data.get("arguments", {})
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        arguments = {}
                arguments = arguments if isinstance(arguments, dict) else {}
                command = str(arguments.get("command", ""))[:4000]
                signature = hashlib.sha256(
                    json.dumps([data.get("name"), arguments], sort_keys=True, default=str).encode()
                ).hexdigest()
                task["activity"] = (
                    task["activity"]
                    + [
                        {
                            "id": str(data.get("id", uuid4().hex))[:200],
                            "name": str(data.get("name", "tool"))[:100],
                            "status": "running",
                            "command": command,
                            "signature": signature,
                            **({"worker": True} if data.get("worker") else {}),
                        }
                    ]
                )[-200:]
                if data.get("name") == "edit_file" and all(
                    isinstance(arguments.get(key), str) for key in ("path", "old_text", "new_text")
                ):
                    # Keep only bounded identities. The detector does not retain replacement
                    # contents, and unsuccessful tool calls never count as completed transitions.
                    path = os.path.normpath(arguments["path"])
                    task["activity"][-1]["edit_transition"] = {
                        "path": hashlib.sha256(path.encode()).hexdigest(),
                        "before": hashlib.sha256(arguments["old_text"].encode()).hexdigest(),
                        "after": hashlib.sha256(arguments["new_text"].encode()).hexdigest(),
                    }
                if sum(item.get("signature") == signature for item in task["activity"][-12:]) >= 3:
                    suggest(
                        task,
                        "repeated_action",
                        "The same action repeated at least three times "
                        "recently. Inspect new evidence, narrow the task, or consult "
                        "another model.",
                    )
            elif kind == "tool_result":
                item = next(
                    (item for item in reversed(task["activity"]) if item["id"] == data.get("id")),
                    None,
                )
                if item is not None:
                    content = str(data.get("content", ""))
                    exit_code = re.search(r"Exit code:\s*(-?\d+)\b", content)
                    # Shell failures can be represented in output without is_error by adapters.
                    failed = bool(data.get("is_error")) or (
                        item["name"] == "run_shell"
                        and (
                            (exit_code is not None and int(exit_code[1]) != 0)
                            or "Timed out after" in content
                        )
                    )
                    status = "failed" if failed else "completed"
                    if failed and content.startswith("Timed out after"):
                        status = "timed_out"
                    elif failed and data.get("unanswered"):
                        status = "unanswered"
                    elif failed and content.lower().startswith("permission denied"):
                        status = "denied"
                    item.update(status=status, summary=content[:1000])
                    transition = item.get("edit_transition")
                    if not failed and transition:
                        recent_edits = [
                            entry["edit_transition"]
                            for entry in task["activity"][-30:]
                            if entry["status"] == "completed"
                            and entry.get("edit_transition")
                            and entry["edit_transition"]["path"] == transition["path"]
                        ]
                        if len(recent_edits) >= 3:
                            first, reverse, last = recent_edits[-3:]
                            if (
                                first["before"] != first["after"]
                                and first["before"] == reverse["after"] == last["before"]
                                and first["after"] == reverse["before"] == last["after"]
                            ):
                                suggest(
                                    task,
                                    "edit_oscillation",
                                    "Recent successful edits reversed the same text change and "
                                    "then repeated it in one file. Inspect the intended behavior "
                                    "and check evidence before editing it again.",
                                )
                recent = task["activity"][-6:]
                if sum(item["status"] in UNSUCCESSFUL for item in recent) >= 3:
                    suggest(
                        task,
                        "repeated_failure",
                        "At least three recent actions failed. "
                        "Review the failures and missing prerequisites before retrying.",
                    )
            elif kind == "error":
                task["last_error"] = str(data.get("message", "Action failed"))[:2000]
            elif kind == "checkpoint_finished":
                task["checkpoint"] = data.get("id")
            elif kind == "turn_finished":
                task["completion"] = str(data.get("reason", "unknown"))[:100]
            elif kind == "todos_updated":
                from smok.todos import validate_todos

                statuses = {
                    "pending": "planned",
                    "in_progress": "running",
                    "done": "completed",
                    "blocked": "blocked",
                }
                task["steps"] = [
                    {"id": item["id"], "title": item["text"], "status": statuses[item["status"]]}
                    for item in validate_todos(data.get("items"))
                ]
            task["updated_at"] = _now()

        self._change(change)
        return new_suggestions

    def _required_verification(self, required, receipt):
        """Bind every required command to the same current project snapshot."""
        expected = [{"command": name, "status": "passed"} for name in required]
        if receipt.get("completion") != "complete" or receipt.get("required_checks") != expected:
            return None
        latest = {
            row["command"]: row
            for row in receipt.get("checks", [])
            if isinstance(row, dict)
            and row.get("workspace") == str(self.root)
            and row.get("source") == "shell"
        }
        signatures = set()
        for name in required:
            row = latest.get(name, {})
            evidence = row.get("file_evidence")
            if (
                row.get("matches_current_files") is not True
                or row.get("ok") is not True
                or not valid_signature(evidence)
                or evidence.get("stable") is not True
            ):
                return None
            signatures.add(evidence["signature"])
        # Foreground signatures use an empty command. Exact commands were bound above.
        if len(signatures) == 1:
            return {"fingerprint": signatures.pop(), "command": ""}
        return None

    def finish(self, task_id, receipt):
        if not isinstance(receipt, dict):
            raise ValueError("A verification receipt is required.")

        def change(state):
            task = _item(state, "tasks", task_id)
            completion = receipt.get("completion") or task.get("completion", "unknown")
            status = {
                "complete": "completed",
                "action_finished": "completed",
                "error": "failed",
                "cancelled": "cancelled",
                **{name: name for name in UNSUCCESSFUL | {"measured", "verified", "preview"}},
            }.get(completion, "needs_review")
            verification = receipt.get("verification")
            required = task.get("required_checks", [])
            satisfied = set()
            if required and status in SUCCESSFUL:
                verification = self._required_verification(required, receipt)
                if verification:
                    satisfied = set(required)
                    status = "verified"
                else:
                    status = "needs_review"
            if status == "verified" and (
                not isinstance(verification, dict)
                or not isinstance(verification.get("fingerprint"), str)
                or not isinstance(verification.get("command"), str)
            ):
                status = "needs_review"
            if status in SUCCESSFUL and any(
                item["status"] in {"running", "needs_review"} | UNSUCCESSFUL
                and not (
                    item["name"] == "run_shell"
                    and not item.get("worker")
                    and item.get("command") in satisfied
                    and item["status"] != "running"
                )
                for item in task["activity"]
            ):
                status = "needs_review"
            if status in SUCCESSFUL and any(
                item["status"] not in SUCCESSFUL for item in task["steps"]
            ):
                status = "needs_review"
            recorded = [c for c in receipt.get("checks", [])[:100] if isinstance(c, dict)]
            checks = [
                {
                    "command": str(check.get("command", ""))[:4000],
                    "ok": check.get("ok") is True,
                    "attribution": str(check.get("attribution", "recorded command"))[:500],
                }
                for check in recorded
            ]
            if status in SUCCESSFUL and any(
                row.get("ok") is not True
                and not (
                    row.get("command") in satisfied
                    and row.get("source") == "shell"
                    and row.get("workspace") == str(self.root)
                )
                for row in recorded
            ):
                status = "needs_review"
            task.update(
                status=status,
                updated_at=_now(),
                receipt={
                    "completion": completion,
                    "outcome": receipt.get("outcome", status),
                    "verification": verification if status == "verified" else None,
                    "checks": checks,
                    **({"required_checks": receipt.get("required_checks", [])} if required else {}),
                    "changed_files": [
                        str(p)[:1000] for p in receipt.get("changed_files", [])[:200]
                    ],
                    "final_bytes_verified": receipt.get("final_bytes_verified") is True,
                    "detail": str(receipt.get("detail", ""))[:3000],
                },
            )
            for item in task["activity"] + task["steps"]:
                if item["status"] == "running":
                    item["status"] = "needs_review"
            if task.get("attempts"):
                task["attempts"][-1].update(finished_at=_now(), status=status)

        return self._change(change)[0]

    def recover(self):
        # Merely opening a project must not create workbench metadata. In particular,
        # setup inspection and disposable project generation remain read-only here.
        if not self._path().exists():
            return self.snapshot()

        def change(state):
            for task in state["tasks"]:
                if task["status"] != "running":
                    continue
                # The lease identifies this exact owner, avoiding PID reuse and preserving
                # work still running in another GUI process (or another Service instance).
                if self._live_owner(task):
                    continue
                task.update(
                    status="needs_review",
                    updated_at=_now(),
                    recovery="Interrupted action. Inspect files and command outcomes before "
                    "continuing; no command has been replayed.",
                )
                for item in task["activity"] + task["steps"]:
                    if item["status"] == "running":
                        item["status"] = "needs_review"

        return self._change(change)[0]

    def reconcile_runs(self, runs):
        """Repair old coroutine-completed labels, preserving later user decisions.

        The receipt must belong to the task's last finished attempt, and its status
        must not have been manually changed afterward. No command is replayed.
        """
        candidates = [run for run in runs if run.get("status") == "completed" and run.get("result")]
        if not candidates or not self._path().exists():
            return

        def change(state):
            latest = {}
            for run in sorted(candidates, key=lambda run: run["started_at"]):
                latest[run["task_id"]] = run
            for task in state["tasks"]:
                run = latest.get(task["id"])
                receipt = task.get("receipt") or {}
                attempt = (task.get("attempts") or [{}])[-1]
                finished = attempt.get("finished_at", "")
                if (
                    not run
                    or task["status"] != "completed"
                    or receipt.get("completion") != "action_finished"
                    or not attempt.get("started_at", "") <= run["started_at"] <= finished
                    or task.get("updated_at", "") > finished
                ):
                    continue
                status = outcome(run["kind"], run["result"])
                if status == "completed":
                    continue
                task["status"] = attempt["status"] = status
                receipt.update(completion=status, outcome=status)
                if status == "verified":
                    evidence = run["result"].get("evidence", {})
                    receipt["verification"] = {
                        key: evidence.get(key) for key in ("fingerprint", "command", "paths")
                    }
                task["updated_at"] = _now()

        self._change(change)

    def prompt_context(self):
        state = self.snapshot()
        scope = state["scope"]
        scope_guidance = {
            "small_repair": "Limit changes to the requested defect and directly necessary checks.",
            "cleanup": "Preserve observable behavior and public interfaces during cleanup.",
            "redesign": "Keep redesign within the requested goal and explain migration impacts.",
        }
        lines = [
            "Project workbench guidance (user-maintained):",
            f"Scope: {scope['level']}. These are prompt instructions, not sandbox enforcement.",
            scope_guidance[scope["level"]],
        ]
        lines.extend("Constraint: " + constraint for constraint in scope["constraints"])
        for decision in state["decisions"]:
            lines.append(
                "Decision: "
                + decision["title"]
                + " => "
                + (
                    decision["resolution"]
                    or "UNRESOLVED; options: " + " / ".join(decision["options"])
                )
            )
        for promise in state["promises"]:
            if promise["approved"]:
                lines.append(
                    f"Approved promise: {promise['title']}\nExplicit check: {promise['check']}"
                )
        for annotation in state["annotations"]:
            if annotation["kind"] == "memory":
                lines.append("Saved project preference: " + annotation["text"])
            elif annotation["kind"] == "budget":
                lines.append(
                    "Budget preference (advisory, not a runtime limit): " + annotation["text"]
                )
        lines.append(
            "Check commands still require normal permissions. A recorded promise is not "
            "proof that it passes. Surface unresolved decisions before assuming an answer."
        )
        text = "\n".join(lines)
        return (
            text
            if len(text) <= 30_000
            else text[:29_800]
            + "\n[Guidance truncated. Inspect the project workbench for omitted constraints.]"
        )

    def continuation(self, task_id=None):
        state = self.snapshot()
        tasks = (
            [_item(state, "tasks", task_id)]
            if task_id
            else [task for task in state["tasks"] if task["status"] not in SUCCESSFUL][-30:]
        )
        lines = [
            "Continue reviewed Smok work. Re-read affected files and inspect uncertain command "
            "outcomes before deciding what to run. Never replay an interrupted command blindly."
        ]
        for task in tasks:
            lines.extend([f"\nTask {task['id']}: {task['title']}", f"Status: {task['status']}"])
            for label, statuses in (
                ("Completed work", SUCCESSFUL),
                (
                    "Remaining work",
                    {"planned", "blocked", "running", "needs_review", "measured", "preview"},
                ),
                ("Failed or cancelled work", UNSUCCESSFUL),
            ):
                items = [
                    item for item in task["steps"] + task["activity"] if item["status"] in statuses
                ]
                lines.append(
                    label
                    + ": "
                    + (
                        "; ".join(
                            item.get("title") or item.get("command") or item.get("name", "step")
                            for item in items[-30:]
                        )
                        or "No explicit items recorded."
                    )
                )
            if task.get("last_error"):
                lines.append("Last error: " + task["last_error"])
            if task.get("recovery"):
                lines.append(task["recovery"])
            if task.get("receipt"):
                lines.append("Last receipt: " + json.dumps(task["receipt"], ensure_ascii=False))
        context = self.prompt_context()
        if context:
            lines.extend(["", context])
        return "\n".join(lines)[:60_000]

    def handoff(self, view, paths=None, purpose="handoff", example="", *, task_id=None):
        if not isinstance(view, dict):
            raise ValueError("A session view is required.")
        state = self.snapshot()
        lines = ["Project task summary (no session transcript or tool output included):"]
        tasks = [_item(state, "tasks", task_id)] if task_id else state["tasks"][-30:]
        for task in tasks:
            if not task_id and view.get("id") and task.get("session_id") not in {None, view["id"]}:
                continue
            lines.append(f"Task: {task['title']} [{task['status']}]")
            lines.extend(f"Step: {step['title']} [{step['status']}]" for step in task["steps"])
        lines.append(self.prompt_context())
        return packet(self.root, "\n".join(lines)[:60_000], view, paths, purpose, example)
