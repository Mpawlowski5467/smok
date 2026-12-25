"""Bounded command/file attribution, without treating exit status as correctness."""

import re

from smok.tools.files import ToolError


def file_signature(root, settings=None):
    # Lazy import: the lab itself uses the tool registry. Share its bounded,
    # symlink-safe source scan and explicitly limited environment coverage.
    from smok.workbench.lab import fingerprint

    try:
        value = fingerprint(root, "", settings)
        return {
            "signature": value["fingerprint"],
            "scope": value["scope"],
            "excluded_count": len(value["excluded"]),
        }
    except (OSError, ValueError, ToolError):
        return {
            "reason": "File attribution unavailable: source scan exceeded its limits or failed."
        }


def command_evidence(before, after):
    if not valid_signature(before) or not valid_signature(after):
        return {"reason": "Files could not be compared before and after this command."}
    if before["signature"] != after["signature"]:
        return {
            "stable": False,
            "reason": "Files or observed environment changed during the command.",
        }
    return {**after, "stable": True}


def valid_signature(value):
    return (
        isinstance(value, dict)
        and isinstance(value.get("signature"), str)
        and re.fullmatch(r"[a-f0-9]{64}", value["signature"]) is not None
    )
