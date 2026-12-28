"""Durable user assessments and bounded, explicitly attributed action receipts."""

import fcntl
import json
import os
import re
from pathlib import Path

from smok.checkpoints import Checkpoints
from smok.evidence import file_signature, valid_signature
from smok.journal import ID_PATTERN
from smok.required_checks import validate_checks
from smok.state import state_path, write_json
from smok.tools.files import unified_diff

MAX_DIFF = 100_000
MAX_SAVED = 8_000_000
MAX_STANDING = 50
MAX_UNMADE = 20


def _path(root, kind, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(ID_PATTERN, identifier):
        raise ValueError("Invalid session ID.")
    return state_path(root, "gui", kind, identifier + ".json")


def _read(path, limit=MAX_SAVED):
    if not path.exists():
        return None
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Saved GUI evidence exceeds its size limit.")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError("Saved GUI evidence is invalid.") from exc
    if not isinstance(value, dict):
        raise ValueError("Saved GUI evidence is invalid.")
    return value


def validate_notes(value):
    if not isinstance(value, dict) or set(value) != {"items", "remaining"}:
        raise ValueError("Acceptance notes need checklist items and remaining work.")
    items, remaining = value["items"], value["remaining"]
    if (
        not isinstance(items, list)
        or len(items) > 100
        or not isinstance(remaining, str)
        or len(remaining) > 20_000
    ):
        raise ValueError("Acceptance notes exceed their size limit.")
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item) != {"text", "done"}
            or not isinstance(item["text"], str)
            or not item["text"].strip()
            or len(item["text"]) > 1000
            or type(item["done"]) is not bool
        ):
            raise ValueError("Each acceptance item needs text and a checkbox value.")
    return {"items": items, "remaining": remaining}


def load_notes(root, identifier):
    try:
        value = _read(_path(root, "acceptance", identifier), limit=1_000_000)
    except OSError as exc:
        raise ValueError("Saved acceptance notes could not be read. Check disk access.") from exc
    if value is None:
        return {"items": [], "remaining": "", "revision": 0, "stored": False}
    if value.get("version") != 1 or type(value.get("revision")) is not int or value["revision"] < 1:
        raise ValueError("Saved acceptance notes are invalid.")
    return {
        **validate_notes(value.get("notes")),
        "revision": value["revision"],
        "stored": True,
    }


def save_notes(root, identifier, notes, revision):
    """A lock plus revision check prevents silent overwrites across tabs/processes."""
    notes = validate_notes(notes)
    if type(revision) is not int or revision < 0:
        raise ValueError("Invalid acceptance notes revision.")
    path = _path(root, "acceptance", identifier)
    descriptor = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = state_path(root, "gui", "acceptance", identifier + ".lock")
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        current = load_notes(root, identifier)
        if revision != current["revision"]:
            raise ValueError(
                "Acceptance notes changed in another window. Keep a copy of your edits "
                "or reload the saved notes before trying again."
            )
        write_json(
            _path(root, "acceptance", identifier),
            {"version": 1, "revision": revision + 1, "notes": notes},
        )
    except OSError as exc:
        raise ValueError(
            "Acceptance notes could not be saved. Check disk access and retry."
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return {**notes, "revision": revision + 1, "stored": True}


def standing_results(report):
    """Results of a task's earlier messages that still say something, oldest first.

    A question changes nothing, and an undo takes back one message. Neither may hide that
    changes from before are still there, or whether they were checked.
    """
    rows = list(report.get("standing", []))
    if report.get("action") != "undo" and (
        report["changed_files"] or report.get("required_checks")
    ):
        required = {item["command"] for item in report.get("required_checks", [])}
        rows.append(
            {
                "action": report.get("action"),
                "checkpoints": report.get("checkpoints", []),
                "changed_files": report["changed_files"][:20],
                "required_checks": report.get("required_checks", []),
                "checks": [
                    {
                        key: row[key]
                        for key in ("command", "ok", "workspace", "source", "file_evidence")
                        if key in row
                    }
                    for row in report["checks"]
                    if row["command"] in required
                ],
            }
        )
    return rows[-MAX_STANDING:]


def standing_result(report):
    """The earlier result a task still stands at, where its last message made none itself."""
    own = any(
        report.get(key) for key in ("changed_files", "required_checks", "unmade", "turned_down")
    )
    rows = report.get("standing")
    return rows[-1] if rows and (report.get("action") == "undo" or not own) else None


def _still_standing(rows, history):
    """The earlier results that were not taken back since, here or in another task."""
    undone = {record["id"] for record in history if record.get("undone")}
    kept = [
        row for row in rows if not row["checkpoints"] or not undone.issuperset(row["checkpoints"])
    ]
    # With the changes gone, a check that ran on them says nothing about the task any more.
    return kept if kept == rows or any(row["changed_files"] for row in kept) else []


def empty_report(*, completion=None, after=None):
    """A result without content. `after` is the task's result before it."""
    standing = standing_results(after) if after else []
    return {
        **({"standing": standing} if standing else {}),
        "checkpoint": None,
        "checkpoints": [],
        "changed_files": [],
        "diff": "",
        "completion": completion,
        "checks": [],
        "workers": [],
        "final_bytes_verified": False,
        "detail": "Nothing has been saved about the files or commands of this task yet.",
    }


def load_report(root, identifier):
    try:
        return _load_report(root, identifier)
    except (ValueError, OSError):
        return {
            **empty_report(),
            "detail": "What was saved about this task is missing or invalid. The conversation "
            "still works. Look at the files and run the checks again.",
        }


def _load_report(root, identifier):
    saved = _read(_path(root, "verification", identifier))
    if saved is None:
        return empty_report()
    report = saved.get("report")
    if (
        saved.get("version") != 1
        or not isinstance(report, dict)
        or not isinstance(report.get("diff"), str)
        or not isinstance(report.get("workers", []), list)
        or not isinstance(report.get("standing", []), list)
        or not _names(report.get("unmade", []))
        or not _names(report.get("turned_down", []))
        or not isinstance(report.get("detail"), str)
        or (report.get("completion") is not None and not isinstance(report["completion"], str))
        or (report.get("task_id") is not None and not isinstance(report["task_id"], str))
        or (
            report.get("checkpoint") is not None
            and (type(report["checkpoint"]) is not int or report["checkpoint"] < 1)
        )
    ):
        raise ValueError("Saved verification receipt is invalid.")
    for result in (report, *report.get("standing", [])):
        _validate_result(result)
    for worker in report.get("workers", []):
        if (
            not isinstance(worker, dict)
            or any(not isinstance(worker.get(key), str) for key in ("id", "workspace", "diff"))
            or type(worker.get("complete")) is not bool
            or not _names(worker.get("changed_files"))
        ):
            raise ValueError("Saved worker verification is invalid.")
    # No current receipt format contains check-to-final-bytes proof.
    return {**empty_report(), **report, "final_bytes_verified": False}


def _names(value):
    return isinstance(value, list) and all(isinstance(name, str) for name in value)


def _validate_result(report):
    """The part that a whole receipt and an earlier result in it have in common."""
    if (
        not isinstance(report, dict)
        or not _names(report.get("changed_files"))
        or not isinstance(report.get("checks"), list)
        or not isinstance(report.get("checkpoints", []), list)
        or not all(type(item) is int for item in report.get("checkpoints", []))
    ):
        raise ValueError("Saved verification receipt is invalid.")
    for check in report["checks"]:
        if (
            not isinstance(check, dict)
            or type(check.get("ok")) is not bool
            or not isinstance(check.get("command"), str)
            or any(
                key in check and not isinstance(check[key], str)
                for key in ("workspace", "source", "attribution", "output")
            )
        ):
            raise ValueError("Saved verification command is invalid.")
    if "required_checks" in report:
        rows = report["required_checks"]
        if not isinstance(rows, list) or not all(
            isinstance(row, dict)
            and isinstance(row.get("status"), str)
            and row["status"]
            in {
                "missing",
                "passed",
                "failed",
                "stale",
                "unavailable",
                "background_running",
                "denied",
                "unanswered",
            }
            for row in rows
        ):
            raise ValueError("Saved required checks are invalid.")
        validate_checks([row.get("command") for row in rows])


def save_report(root, identifier, report):
    if len(json.dumps(report).encode()) > MAX_SAVED - 100:
        raise ValueError("Verification receipt exceeds its size limit.")
    write_json(_path(root, "verification", identifier), {"version": 1, "report": report})


def refresh_attribution(root, report, *, background_running=False, settings=None):
    """Recompare recorded bytes when opening a receipt, including after a restart."""
    checks = [
        {key: value for key, value in row.items() if key != "matches_current_files"}
        for row in report["checks"]
    ]
    attributed = [row for row in checks if "file_evidence" in row]
    current = file_signature(root, settings) if attributed else None
    blocked = background_running or report.get("background_running", False)
    for row in attributed:
        saved = row["file_evidence"]
        matches = (
            not blocked
            and row.get("ok") is True
            and row.get("workspace") == str(root)
            and row.get("source") == "shell"
            and valid_signature(saved)
            and saved.get("stable") is True
            and valid_signature(current)
            and saved["signature"] == current["signature"]
        )
        row["matches_current_files"] = matches
        row["attribution"] = (
            "The files and the environment are still as they were when this command ran. "
            "That it succeeded does not prove correctness."
            if matches
            else "This command did not succeed."
            if row.get("ok") is not True
            else "This result may be out of date: files changed since, they could not be "
            "compared, or a background command may still be changing them."
        )
    result = {
        **{
            key: value
            for key, value in report.items()
            if key not in {"current_file_checks", "stands"}
        },
        "checks": checks,
        "final_bytes_verified": False,
    }
    if attributed:
        result["current_file_checks"] = sum(
            row.get("matches_current_files") is True for row in checks
        )
    if report.get("required_checks"):
        # A saved success is historical. Recheck the latest exact foreground
        # attempt, never a worker's result, a similar command or an earlier pass.
        latest = {
            row["command"]: row
            for row in checks
            if row.get("workspace") == str(root) and row.get("source") == "shell"
        }
        required = []
        for item in report["required_checks"]:
            command, status = item["command"], item["status"]
            if status == "passed":
                row = latest.get(command, {})
                if blocked:
                    status = "background_running"
                elif (
                    not row.get("ok")
                    or not valid_signature(row.get("file_evidence"))
                    or not valid_signature(current)
                ):
                    status = "unavailable"
                elif not row.get("matches_current_files"):
                    status = "stale"
            required.append({"command": command, "status": status})
        result["required_checks"] = required
    if earlier := standing_result(report):
        result["stands"] = refresh_attribution(
            root, earlier, background_running=blocked, settings=settings
        )
    return result


def _diff(checkpoints, before, after, paths, limit):
    pieces, size = [], 0
    for name in paths:
        old, new = before.get(name), after.get(name)
        text = ""
        if old and new and (old["kind"], old.get("mode")) != (new["kind"], new.get("mode")):
            text += f"File type or permissions changed: {name}\n"
        if any(entry and entry["kind"] == "directory" for entry in (old, new)):
            text += f"Folder changed: {name}\n"
        elif any(entry and entry.get("size", 0) > MAX_DIFF for entry in (old, new)):
            text += f"Large file changed (diff omitted): {name}\n"
        else:
            previous = checkpoints._blob(old) if old else b""
            current = checkpoints._blob(new) if new else b""
            if b"\0" in previous or b"\0" in current:
                text += f"Binary file changed: {name}\n"
            else:
                text += unified_diff(
                    previous.decode(errors="replace").splitlines(True),
                    current.decode(errors="replace").splitlines(True),
                    fromfile="a/" + name if old else "/dev/null",
                    tofile="b/" + name if new else "/dev/null",
                )
                if previous == current and old != new:
                    text += f"File details changed, but not its text: {name}\n"
        pieces.append(text[: max(0, limit - size)])
        size += len(text)
        if size >= limit:
            pieces.append("\n[Diff preview truncated; changed-file list is complete.]\n")
            break
    return "".join(pieces)


class VerificationRecorder:
    def __init__(self, root, action, after=None, *, writes=True):
        # Where nothing may be written, as in plan mode, a refused change is no surprise.
        self.root, self.action, self.writes = Path(root), action, writes
        self.standing = standing_results(after) if after else []
        # File changes under way by call ID, then the latest try for each file that failed.
        # The person turned down those in the last one.
        self.tries, self.turned_down, self.failed_tries, self.refused_tries = {}, set(), {}, {}
        checkpoints = Checkpoints(self.root)
        self.before = {row["id"]: row for row in checkpoints.list()}
        self.calls, self.checks, self.workers = {}, [], {}
        self.worker_checks = {}
        self.required_checks, self.checks_reported = [], False

    def observe(self, event):
        """Record bounded event data only; snapshot/diff I/O happens after the action."""
        data = event.data
        workspace = data.get("workspace", str(self.root))
        if self.writes and workspace == str(self.root) and not data.get("worker"):
            self._observe_change(event.type, data)
        if event.type == "turn_started" and data.get("required_checks"):
            self.required_checks = [
                {"command": command, "status": "unavailable"} for command in data["required_checks"]
            ]
        elif event.type == "required_checks" and not data.get("retrying"):
            self.required_checks, self.checks_reported = data["checks"], True
        elif event.type == "worker_started":
            self.workers[data["id"]] = {
                "id": data["id"],
                "workspace": workspace,
                "changed_files": [],
                "diff": "",
                "complete": False,
            }
        elif event.type == "diff" and data.get("worker") in self.workers:
            worker = self.workers[data["worker"]]
            if isinstance(data.get("path"), str) and data["path"] not in worker["changed_files"]:
                worker["changed_files"].append(data["path"])
            worker["diff"] = (worker["diff"] + data.get("diff", ""))[:MAX_DIFF]
        elif event.type == "worker_evidence":
            worker = self.workers.setdefault(
                data["id"],
                {
                    "id": data["id"],
                    "workspace": workspace,
                    "changed_files": [],
                    "diff": "",
                    "complete": False,
                },
            )
            worker.update(
                {
                    k: data[k]
                    for k in ("workspace", "changed_files", "diff", "complete", "diff_truncated")
                    if k in data
                }
            )
            if "checks" in data:
                self.worker_checks[data["id"]] = [
                    self._check(row, workspace, "worker") for row in data["checks"]
                ]
        elif (
            event.type == "tool_call"
            and data.get("name") == "run_shell"
            and workspace != str(self.root)
        ):
            try:
                args = json.loads(data.get("arguments", "{}"))
            except (ValueError, TypeError):
                return
            if isinstance(args, dict) and isinstance(args.get("command"), str):
                self.calls[(data.get("id"), workspace)] = args["command"][:4000]
        elif event.type == "tool_result":
            command = self.calls.pop((data.get("id"), workspace), None)
            if command is not None:
                self.checks.append(
                    self._check(
                        {
                            "command": command,
                            "ok": not data.get("is_error", False),
                            "output": data.get("content", ""),
                        },
                        workspace,
                        "worker",
                    )
                )

    def _observe_change(self, kind, data):
        """Remember a file change that was refused, unless a later one to that file worked.

        A model can say that it made a change which was never written. The person who turned
        one down knows that it was not made, so that is kept apart. One that nobody answered in
        time stays, because nobody may have seen it.
        """
        identifier = data.get("id")
        if kind == "tool_call" and data.get("name") in {"write_file", "edit_file"}:
            try:
                args = json.loads(data.get("arguments", "{}"))
            except (ValueError, TypeError, RecursionError):
                return
            if isinstance(args, dict) and isinstance(args.get("path"), str):
                path = Path(os.path.normpath(self.root / args["path"][:500]))
                name = (
                    path.relative_to(self.root).as_posix()
                    if path.is_relative_to(self.root)
                    else args["path"][:500]
                )
                self.tries[identifier] = (name, args)
        elif kind == "permission_resolved" and data.get("approved") is False:
            if not data.get("unanswered"):
                self.turned_down.add(identifier)
        elif kind == "tool_result" and identifier in self.tries:
            name, args = self.tries.pop(identifier)
            self.failed_tries.pop(name, None)
            self.refused_tries.pop(name, None)
            if data.get("is_error"):
                refused = identifier in self.turned_down
                (self.refused_tries if refused else self.failed_tries)[name] = args

    def _missing(self, tries):
        """Files of these tries that don't have the wanted text either way."""

        def there(name, args):
            path = self.root / name
            if not path.is_relative_to(self.root):
                return False
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                return False
            if "content" in args:
                return text == args["content"]
            old, new = args.get("old_text"), args.get("new_text")
            if not isinstance(old, str) or not isinstance(new, str):
                return False
            return new in text if new else old not in text

        return [name for name, args in tries.items() if not there(name, args)][:MAX_UNMADE]

    @staticmethod
    def _last_seen(command, checks):
        """How a required check stood when the person stopped the message before its end."""
        row = next(
            (r for r in reversed(checks) if r["command"] == command and r["source"] == "shell"),
            None,
        )
        if row is None:
            return "missing"
        evidence = row.get("file_evidence", {})
        return (
            "failed"
            if not row["ok"]
            else "stale"
            if evidence.get("stable") is False
            # Compared with the files as they are now wherever it is shown.
            else "passed"
            if valid_signature(evidence)
            else "unavailable"
        )

    @staticmethod
    def _check(row, workspace, source=None):
        source = source or (
            "background" if row.get("background_job") else "hook" if row.get("hook") else "shell"
        )
        return {
            "command": str(row.get("command") or row.get("hook") or "Command")[:4000],
            "ok": row.get("ok") is True,
            "output": str(row.get("output", ""))[-4000:],
            "workspace": workspace,
            "source": source,
            **(
                {"file_evidence": row["file_evidence"]}
                if source == "shell" and isinstance(row.get("file_evidence"), dict)
                else {}
            ),
            "attribution": (
                "This background command ended while Smok worked. It may have started earlier."
                if source == "background"
                else "Ran in this folder while Smok worked on your message."
            ),
        }

    def finish(self, evidence, completion, *, background_running=False, settings=None):
        checkpoints = Checkpoints(self.root)
        checkpoints.list()
        selected = []
        for record in checkpoints.history:
            original = self.before.get(record["id"])
            if "after" not in record:
                continue
            if original is None or not original["undone"] and record.get("undone"):
                selected.append(record)
        changed, diffs, ids = set(), [], []
        for record in selected:
            before, after = record["before"]["entries"], record["after"]["entries"]
            if record.get("undone"):
                before, after = after, before
            paths = Checkpoints.changed(before, after)
            changed.update(paths)
            ids.append(record["id"])
            remaining = MAX_DIFF - sum(map(len, diffs))
            if remaining > 0:
                diffs.append(
                    f"Checkpoint {record['id']} ({'undo' if record.get('undone') else 'changes'})\n"
                )
                diffs.append(_diff(checkpoints, before, after, paths, remaining))
        captured_workspaces = {self.workers[key].get("workspace") for key in self.worker_checks}
        checks = (
            [self._check(row, str(self.root)) for row in evidence]
            + [row for row in self.checks if row["workspace"] not in captured_workspaces]
            + [row for rows in self.worker_checks.values() for row in rows]
        )
        detail = (
            "The changes listed are all those made while Smok worked on your last message, "
            "also by commands. Copies made by helpers are listed apart, and edits made later "
            "are not included. To tell whether a result still counts, Smok compares the "
            "project's ordinary files. It does not see changes to files Git ignores, links, "
            "files that often hold passwords or keys, installed packages, or anything on "
            "another computer, and it can't compare very large projects. Files that match "
            "do not prove correctness."
        )
        if background_running:
            detail += " Background commands are still running and may change files after this."
        if not selected:
            detail += " No checkpoint was saved for this message."
        if len(checks) > 50:
            detail += " Only 50 commands are shown, with the latest run of each check among them."
            required = {item["command"] for item in self.required_checks}
            keep = {
                row["command"]: i
                for i, row in enumerate(checks)
                if row["source"] == "shell" and row["command"] in required
            }
            retained = set(keep.values())
            for i in reversed(range(len(checks))):
                if len(retained) == 50:
                    break
                retained.add(i)
            checks = [checks[i] for i in sorted(retained)]
        if self.required_checks and not self.checks_reported:
            own = [row for row in checks if row["workspace"] == str(self.root)]
            self.required_checks = [
                {**item, "status": self._last_seen(item["command"], own)}
                for item in self.required_checks
            ]
        standing = _still_standing(self.standing, checkpoints.history)
        unmade, refused = self._missing(self.failed_tries), self._missing(self.refused_tries)
        return refresh_attribution(
            self.root,
            {
                **empty_report(completion=completion),
                **({"standing": standing} if standing else {}),
                **({"unmade": unmade} if unmade else {}),
                **({"turned_down": refused} if refused else {}),
                "action": self.action,
                "workspace": str(self.root),
                "checkpoint": ids[-1] if ids else None,
                "checkpoints": ids,
                "changed_files": sorted(changed),
                "diff": "".join(diffs),
                "checks": checks,
                **({"required_checks": self.required_checks} if self.required_checks else {}),
                "workers": list(self.workers.values()),
                "detail": detail,
                **({"background_running": True} if background_running else {}),
            },
            background_running=background_running,
            settings=settings,
        )
