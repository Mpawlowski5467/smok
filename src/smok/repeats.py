"""Notice when a model asks for the same thing again although nothing can come of it.

A local model that finds no way on often repeats one call until the turn's limit of model
calls, and the turn then ends without a word. Many get out of it by themselves, so the turn
is not cut short early: it ends after ``AFTER`` such calls, or after ``LAST`` when only one
model call is left. That call is used for an answer.
"""

import json
import re
from dataclasses import dataclass

from smok.tools.files import UNCHANGED

AFTER, LAST = 5, 3
# With the files unchanged, neither a lookup nor a refused edit can turn out differently.
LOOKUPS = frozenset({"read_file", "list_dir", "grep", "glob", "read_output", "repo_map"})
EDITS = frozenset({"write_file", "edit_file"})
ARCHIVE = re.compile(r"\b[0-9a-f]{32}\b")  # a new id for each long result
# A model that was asked only for what it had changed told of a change it had not made, and
# one that was not told what the refused edit means told of a file it had not written.
REFUSED_EDIT = "Your {name} call for {path} was refused {times} times, so that change was not made"
SAME_CALL = "You made the same {name} call {times} times and it changed nothing"
ANSWER = (
    ", and no further tool will run in this turn. Files changed by your edits in this turn: "
    "{changed}. Answer the user now, in a few sentences: what is done, what you checked, and "
    "what is still not done."
)


def signature(call):
    try:
        return call.name, json.dumps(json.loads(call.arguments), sort_keys=True)
    except (ValueError, RecursionError):
        return call.name, call.arguments


@dataclass
class Row:
    call: object
    times: int = 0
    request: int | None = None
    text: str | None = None


class Repeats:
    """Counts the calls made in vain since the last edit that was applied."""

    def __init__(self):
        self.rows = {}
        self.changed = {}  # the files of all edits that were applied, in order

    def add(self, call, result, request, *, denied=False):
        """Several equal calls in one reply, to model call ``request``, count once."""
        if denied or call.name in LOOKUPS or (call.name in EDITS and result.is_error):
            row = self.rows.setdefault(signature(call), Row(call))
            if call.name in LOOKUPS and not denied and UNCHANGED not in result.content:
                # A log that a command still writes to says something new each time.
                text = ARCHIVE.sub("", result.content)
                if row.text not in (None, text):
                    row.times, row.request = 0, None
                row.text = text
            row.times += row.request != request
            row.request, row.call = request, call
        elif call.name in EDITS:
            self.rows = {}
            self.changed[self.path(call)] = True
        elif call.name != "write_todos":
            # A command may have changed something, or have waited for it, so a look is worth
            # while. An edit that was refused before and after it is still the same edit.
            self.look_again()

    @staticmethod
    def path(call):
        try:
            return json.loads(call.arguments)["path"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return None  # a malformed call, which is refused too

    def look_again(self):
        self.rows = {key: row for key, row in self.rows.items() if key[0] not in LOOKUPS}

    def stuck(self, calls_left):
        """The call the model does not get away from and how often it was made, or None."""
        row = max(self.rows.values(), key=lambda row: row.times, default=None)
        if row and (row.times >= AFTER or (row.times >= LAST and calls_left == 1)):
            return row.call, row.times
        return None

    def ask(self, stuck):
        """What the model reads in place of another result."""
        call, times = stuck
        path = self.path(call) if call.name in EDITS else None
        return (REFUSED_EDIT if path else SAME_CALL).format(
            name=call.name, path=path, times=times
        ) + ANSWER.format(changed=", ".join(self.changed) or "none")
