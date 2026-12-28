"""User-selected checks for one Build request. This module never executes a command."""

import asyncio
import json

from smok.evidence import file_signature, valid_signature
from smok.types import Event


def validate_checks(value) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("Provide a list of at most 8 required checks.")
    for command in value:
        if (
            not isinstance(command, str)
            or not 1 <= len(command) <= 500
            or not command.isprintable()
            or command != command.strip()
        ):
            raise ValueError(
                "Each required check must be a single line of 1–500 printable characters "
                "without surrounding whitespace."
            )
    if len(set(value)) != len(value) or sum(map(len, value)) > 2000:
        raise ValueError("Use distinct required checks totaling at most 2,000 characters.")
    return tuple(value)


class RequiredChecks:
    """Track only the latest matching primary tool attempt, including denied attempts."""

    def __init__(self, commands):
        self.commands = commands
        self.status = dict.fromkeys(commands, "missing")
        self.signatures = {}
        self.retried = False
        self.reported = False
        self.reminder = ""
        self.answer = None
        self.shadow = None

    def hint(self):
        return (
            "\nREQUIRED CHECKS for this request only. Run each exact command separately "
            "via run_shell on the final files. Use normal approvals. Never bypass a denial. "
            "Passing requires a successful foreground result on unchanged source files. "
            "If blocked, explain why. Commands (JSON): "
            + json.dumps(self.commands, ensure_ascii=False)
            + "\n"
            + self.reminder
        )

    def observe(self, call, result, evidence, *, denied, unanswered=False):
        # A failed preparation, denial or hook may have produced no shell receipt, or
        # a successful receipt followed by a tool error. Neither revives an older pass.
        try:
            args = json.loads(call.arguments)
        except (ValueError, RecursionError):
            return
        command = args.get("command") if isinstance(args, dict) else None
        if not isinstance(command, str) or command not in self.status:
            return
        self.signatures.pop(command, None)
        if result.is_error:
            self.status[command] = "unanswered" if unanswered else "denied" if denied else "failed"
            return
        self.status[command] = "unavailable"
        for row in reversed(evidence):
            if "hook" in row or "background_job" in row or row.get("command") != command:
                continue
            saved = row.get("file_evidence", {})
            if row.get("ok") is True and saved.get("stable") is False:
                self.status[command] = "stale"
            elif row.get("ok") is True and saved.get("stable") is True and valid_signature(saved):
                self.signatures[command] = saved["signature"]
            break

    def interrupted(self):
        # A provisional comparison is not a final observation on an interrupted turn.
        for command in self.signatures:
            self.status[command] = "unavailable"
        return self.report()

    def report(self, *, retrying=False):
        return Event(
            "required_checks",
            {
                "checks": [
                    {"command": command, "status": status}
                    for command, status in self.status.items()
                ],
                "passed": all(status == "passed" for status in self.status.values()),
                "retrying": retrying,
            },
        )

    async def assess(self, tools, *, can_retry):
        if self.signatures:
            current = await asyncio.to_thread(
                file_signature, tools.workspace.root, tools.execution_settings()
            )
            running = tools.background_running()
            for command, signature in self.signatures.items():
                if running:
                    self.status[command] = "background_running"
                elif not valid_signature(current):
                    self.status[command] = "unavailable"
                else:
                    self.status[command] = (
                        "passed" if signature == current["signature"] else "stale"
                    )
        unmet = set(self.status.values()) - {"passed"}
        retry = bool(
            unmet and not self.retried and can_retry and unmet <= {"missing", "failed", "stale"}
        )
        report = self.report(retrying=retry)
        if retry:
            self.retried = True
            self.reminder = (
                "Your draft was withheld. Address these unmet checks within the remaining "
                "budget, then finish. Do not retry denied actions. Results in command order: "
                + ", ".join(self.status.values())
                + ".\n"
            )
        return report
