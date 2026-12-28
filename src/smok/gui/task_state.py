"""How each task in the list ended, or what it waits for, in one word.

Everything here comes from what is already saved about a task. The list is read every few
seconds, so receipts are reduced to a few facts once and compared with a shared signature
of the project's files instead of being compared one by one.
"""

from smok.evidence import valid_signature
from smok.gui.verification import load_report, standing_result

ENDINGS = {
    "running": "interrupted",  # no ending was recorded
    "stalled": "interrupted",
    "iteration_limit": "interrupted",
    "budget_limit": "interrupted",
    "time_limit": "interrupted",
    "cancelled": "stopped",
    "action_finished": "stopped",
    "checks_unmet": "failed",
    "no_candidate": "failed",
}


def receipt_facts(root, identifier):
    """What the list needs from a saved receipt, without its diffs and command output."""
    last = load_report(root, identifier)
    # A question or an undo leaves the task where an earlier message brought it.
    report = standing_result(last) or last
    latest = {
        row["command"]: row
        for row in report["checks"]
        if row.get("workspace") == str(root) and row.get("source") == "shell"
    }
    checks = []
    for item in report.get("required_checks") or []:
        status, signature = item["status"], None
        if status == "passed":
            row = latest.get(item["command"], {})
            evidence = row.get("file_evidence")
            if row.get("ok") and valid_signature(evidence) and evidence.get("stable") is True:
                signature = evidence["signature"]
            else:
                status = "unavailable"
        checks.append((status, signature))
    return {
        "changed": bool(report["changed_files"]),
        "undone": report.get("action") == "undo",
        "unmade": bool(report.get("unmade")),
        "turned_down": bool(report.get("turned_down")),
        "checks": checks,
    }


def needs_signature(facts):
    return any(status == "passed" for status, _ in facts["checks"])


def finished_state(facts, signature):
    """The state of a task whose last turn came to its own end."""
    if facts["undone"]:
        return "undone"
    states = {
        "stale" if status == "passed" and saved != signature else status
        for status, saved in facts["checks"]
    }
    if states & {"failed", "denied"}:
        return "failed"
    if facts["unmade"] and not facts["changed"]:
        # It tried to change something and changed nothing: no check can make that done.
        return "interrupted"
    if facts["turned_down"] and not facts["changed"]:
        # The person knows it, but the model may have ended with "I will now change it".
        return "declined"
    if states == {"passed"}:
        return "checked"
    if "stale" in states and not states & {"missing", "unanswered"}:
        # Without a comparison, nothing says that the files changed either.
        return "stale" if signature else "unchecked"
    return "unchecked" if states or facts["changed"] else "answered"


def task_state(row, facts, signature, *, waiting=False, busy=False, question=False):
    if waiting:
        return "waiting"
    if busy:
        return "working"
    if question:
        return "question"
    if row["versions"]:
        return "choose"
    completion = row["summary"]["completion"]
    if completion is None and not row["turns"] and not row["summary"]["request"]:
        return "new"
    if completion in ENDINGS:
        return ENDINGS[completion]
    if completion not in {None, "complete"}:
        return "error"
    return finished_state(facts, signature)
