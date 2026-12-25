"""Durable user assessments and bounded, explicitly attributed action receipts."""

import difflib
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

MAX_DIFF = 100_000
MAX_SAVED = 8_000_000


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


def empty_report(*, completion=None):
    return {
        "checkpoint": None,
        "checkpoints": [],
        "changed_files": [],
        "diff": "",
        "completion": completion,
        "checks": [],
        "workers": [],
        "final_bytes_verified": False,
        "detail": "No completed action receipt is available. Historical commands are not "
        "attributed to the current file contents.",
    }


def load_report(root, identifier):
    try:
        return _load_report(root, identifier)
    except (ValueError, OSError):
        return {
            **empty_report(),
            "detail": "The saved verification receipt is unavailable or invalid. Session "
            "history remains usable; inspect the files and rerun relevant checks.",
        }


def _load_report(root, identifier):
    saved = _read(_path(root, "verification", identifier))
    if saved is None:
        return empty_report()
    report = saved.get("report")
    if (
        saved.get("version") != 1
        or not isinstance(report, dict)
        or not isinstance(report.get("changed_files"), list)
        or not all(isinstance(path, str) for path in report["changed_files"])
        or not isinstance(report.get("diff"), str)
        or not isinstance(report.get("checks"), list)
        or not isinstance(report.get("workers", []), list)
        or not isinstance(report.get("detail"), str)
        or (report.get("completion") is not None and not isinstance(report["completion"], str))
        or (report.get("task_id") is not None and not isinstance(report["task_id"], str))
        or (
            report.get("checkpoint") is not None
            and (type(report["checkpoint"]) is not int or report["checkpoint"] < 1)
        )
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
            }
            for row in rows
        ):
            raise ValueError("Saved required checks are invalid.")
        validate_checks([row.get("command") for row in rows])
    for worker in report.get("workers", []):
        if (
            not isinstance(worker, dict)
            or any(not isinstance(worker.get(key), str) for key in ("id", "workspace", "diff"))
            or type(worker.get("complete")) is not bool
            or not isinstance(worker.get("changed_files"), list)
            or not all(isinstance(path, str) for path in worker["changed_files"])
        ):
            raise ValueError("Saved worker verification is invalid.")
    # No current receipt format contains check-to-final-bytes proof.
    return {**empty_report(), **report, "final_bytes_verified": False}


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
            "Current source bytes and environment match the observations before and after "
            "this command. "
            "Its exit status does not establish test coverage or correctness."
            if matches
            else "No current file attribution: files changed, comparison was unavailable, "
            "or a background command may still be changing them."
        )
    result = {
        **{key: value for key, value in report.items() if key != "current_file_checks"},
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
    return result


def _diff(checkpoints, before, after, paths, limit):
    pieces, size = [], 0
    for name in paths:
        old, new = before.get(name), after.get(name)
        text = ""
        if old and new and (old["kind"], old.get("mode")) != (new["kind"], new.get("mode")):
            text += f"Type or mode changed: {name}\n"
        if any(entry and entry["kind"] == "directory" for entry in (old, new)):
            text += f"Directory boundary changed: {name}\n"
        elif any(entry and entry.get("size", 0) > MAX_DIFF for entry in (old, new)):
            text += f"Large file changed (diff omitted): {name}\n"
        else:
            previous = checkpoints._blob(old) if old else b""
            current = checkpoints._blob(new) if new else b""
            if b"\0" in previous or b"\0" in current:
                text += f"Binary file changed: {name}\n"
            else:
                text += "".join(
                    difflib.unified_diff(
                        previous.decode(errors="replace").splitlines(True),
                        current.decode(errors="replace").splitlines(True),
                        fromfile="a/" + name if old else "/dev/null",
                        tofile="b/" + name if new else "/dev/null",
                    )
                )
                if previous == current and old != new:
                    text += f"File metadata changed: {name}\n"
        pieces.append(text[: max(0, limit - size)])
        size += len(text)
        if size >= limit:
            pieces.append("\n[Diff preview truncated; changed-file list is complete.]\n")
            break
    return "".join(pieces)


class VerificationRecorder:
    def __init__(self, root, action):
        self.root, self.action = Path(root), action
        checkpoints = Checkpoints(self.root)
        self.before = {row["id"]: row for row in checkpoints.list()}
        self.calls, self.checks, self.workers = {}, [], {}
        self.worker_checks = {}
        self.required_checks = []

    def observe(self, event):
        """Record bounded event data only; snapshot/diff I/O happens after the action."""
        data = event.data
        workspace = data.get("workspace", str(self.root))
        if event.type == "turn_started" and data.get("required_checks"):
            self.required_checks = [
                {"command": command, "status": "unavailable"} for command in data["required_checks"]
            ]
        elif event.type == "required_checks" and not data.get("retrying"):
            self.required_checks = data["checks"]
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
                "Background job completed during this action; it may have started earlier."
                if source == "background"
                else "Recorded in this workspace during the action."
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
            "Changes come from completed checkpoint boundaries for this action, including "
            "shell writes and accepted worker patches. Isolated worker changes are separate. "
            "Commands are attributed to their execution workspace. File comparisons cover "
            "regular source files within scan limits. They exclude untracked ignored files, "
            "symlinks, common secret files, installed dependencies and remote state. Matching "
            "bytes do not establish test coverage or correctness. Later edits are not included "
            "in this saved diff."
        )
        if background_running:
            detail += " Background jobs are still running and may change files after this receipt."
        if not selected:
            detail += " This action produced no completed workspace checkpoint."
        if len(checks) > 50:
            detail += " Up to 50 commands are shown, including the latest required checks."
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
        return refresh_attribution(
            self.root,
            {
                **empty_report(completion=completion),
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
