"""Distinguish execution receipts from proof that the requested work succeeded."""

SUCCESSFUL = {"completed", "verified"}
UNSUCCESSFUL = {"denied", "unanswered", "timed_out", "failed", "cancelled", "inconclusive"}


def outcome(kind, result):
    """Classify a lab receipt without treating a returned object as success.

    Only a promise with a stable source fingerprint can claim verification.
    Results saved by kinds that Smok no longer runs are still read: there, a nonzero exit
    can be a measured prediction, a rehearsed failure or a version broken on purpose.
    """
    if not isinstance(result, dict):
        return "inconclusive"
    status = result.get("status")
    if kind == "failure" and status == "passed":
        return "measured"

    def checks(value):
        if isinstance(value, list):
            return [row for child in value for row in checks(child)]
        if not isinstance(value, dict):
            return []
        return [value] + [
            row for key in ("result", "runs", "baseline") for row in checks(value.get(key))
        ]

    rows = checks(result)
    broken = result.get("broken_result")
    if isinstance(broken, dict) and (
        broken.get("status") in {"denied", "unanswered", "timed_out"} or broken.get("timed_out")
    ):
        rows.append(broken)
    if any(row.get("status") == "denied" for row in rows):
        return "denied"
    if any(row.get("status") == "unanswered" for row in rows):
        return "unanswered"
    if any(row.get("timed_out") or row.get("status") == "timed_out" for row in rows):
        return "timed_out"
    if status == "measured":
        return "measured"
    if any(row.get("status") in {"failed", "conflict"} for row in rows):
        return "failed"
    if kind == "promise" and status == "passed" and result.get("final_bytes_verified") is True:
        return "verified"
    if status in {"completed", "cancelled", "preview", "interrupted", "needs_review"}:
        return status
    if status == "passed":
        return "measured"
    return "inconclusive"
