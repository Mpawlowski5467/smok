import difflib
import hashlib
import os
import re
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from smok.tools import edit_hints

MAX_FILE_BYTES = 16 * 1_048_576
MAX_OUTPUT_CHARS = 24_000
UNCHANGED = "unchanged since your earlier read_file"
# write_file on a file at least this long, keeping under half its lines, is refused once.
SHRINK_GUARD_LINES = 40
# Exact edits remembered per file, to say what replaced text that is asked for again.
EDIT_MEMORY = 8
EDIT_MEMORY_CHARS = 20_000
# About what a default read_file call returns. A model pointed to the lines reads them
# anyway, at greater cost, and then often sends its old text again.
QUOTED_TEXT_CHARS = 8_000
# A longer place is described by its lines that differ from old_text, not sent back whole.
QUOTED_TEXT_LINES = 12
PROTECTED_NAMES = frozenset({".git", ".smok"})


def protected_name(name: str) -> bool:
    # Reserve aliases on every platform so a workspace has the same boundary when
    # moved between case-sensitive and case-insensitive filesystems.
    return name.casefold() in PROTECTED_NAMES


class ToolError(Exception):
    """A recoverable tool error that should be returned to the model."""


def bounded(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[Output truncated; use a smaller range.]"


def unified_diff(before: list[str], after: list[str], fromfile: str, tofile: str) -> str:
    """A unified diff of two lists of lines that keep their endings.

    ``difflib`` repeats a line exactly, so one without a final newline would run into the
    next: ``-old+new``. Such a line is ended here and marked the way ``diff`` marks it.
    """
    output = []
    for line in difflib.unified_diff(before, after, fromfile=fromfile, tofile=tofile):
        output.append(line)
        if not line.endswith("\n"):
            ended = line.splitlines() != [line]
            output.append("\n" if ended else "\n\\ No newline at end of file\n")
    return "".join(output)


@dataclass(frozen=True)
class PendingWrite:
    path: str
    content: str
    expected_hash: str | None
    diff: str
    resolved_path: Path
    # (old_text, new_text) when this write is one whole edit_file call.
    edit: tuple[str, str] | None = None
    # The text the file has now; empty for a new file.
    before: str = ""


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Workspace must be a directory.")
        self.read_hashes: dict[Path, str] = {}
        # Shrinking whole-file writes already refused once: (file, hash of the new content).
        self.shrink_refused: set[tuple[Path, str]] = set()
        # The latest exact edits applied to each file, oldest first.
        self.applied_edits: dict[Path, list[tuple[str, str]]] = {}
        self.read_views: dict[Path, tuple[str, set[tuple[int, int]]]] = {}
        self.output_limit = MAX_OUTPUT_CHARS

    def output(self, text):
        return bounded(text, self.output_limit) if self.output_limit is not None else text

    def resolve(self, raw: str) -> Path:
        candidate = (self.root / raw).resolve()
        if not candidate.is_relative_to(self.root):
            raise ToolError("Path is outside the workspace.")
        if any(protected_name(p) for p in candidate.relative_to(self.root).parts):
            raise ToolError("Smok and Git metadata are protected from file tools.")
        return candidate

    def _read(self, path: Path) -> bytes:
        if not path.is_file():
            raise ToolError("Path is not a regular file.")
        # Bound the read itself, not just the returned text.
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ToolError("File exceeds the 16 MiB limit. Use a targeted shell command.")
        if b"\0" in raw:
            raise ToolError("Binary files are not supported by text tools.")
        return raw

    def read_file(self, path: str, offset: int = 1, limit: int = 200) -> str:
        offset = max(1, offset)
        resolved = self.resolve(path)
        raw = self._read(resolved)
        text = raw.decode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        lines = text.splitlines()
        if lines and offset > len(lines):
            # An empty range under "showing 900-285" was asked for again and again. Nothing
            # was shown, so this is not recorded as a read and never earns the note below.
            return (
                f"{path}: {len(lines)} lines; offset {offset} is past the end, so no lines "
                f"are shown. Use an offset from 1 to {len(lines)}."
            )
        end = min(offset - 1 + limit, len(lines))
        # Said last, where it is hardest to miss: a model that needs code past the range
        # otherwise tends to ask for the same lines again.
        rest = (
            f"Lines {end + 1}-{len(lines)} are not shown. Continue with read_file offset={end + 1}."
            if end < len(lines)
            else ""
        )
        # read_hashes is cleared whenever earlier results may have left the context
        # (compaction, drops, undo), which also invalidates these served ranges.
        served_digest, ranges = self.read_views.get(resolved, (None, set()))
        current = self.read_hashes.get(resolved) == digest == served_digest
        if current and (offset, limit) in ranges:
            # Said once. A local model that wants the text again repeats the call until the
            # step limit, so the next request for this range shows the text.
            ranges.discard((offset, limit))
            return (
                f"{path}: {UNCHANGED} of this range (offset "
                f"{offset}, limit {limit}). That result above is still current; use it."
                + (" " + rest if rest else "")
            )
        self.read_hashes[resolved] = digest
        self.read_views[resolved] = (digest, (ranges if current else set()) | {(offset, limit)})
        selected = lines[offset - 1 : offset - 1 + limit]
        output = "\n".join(f"{i} | {line}" for i, line in enumerate(selected, start=offset))
        return self.output(
            f"{path}: {len(lines)} lines; showing {offset}-{end}\n{output}"
            + (f"\n[{rest}]" if rest else "")
        )

    def list_dir(self, path: str = ".") -> str:
        resolved = self.resolve(path)
        if not resolved.is_dir():
            raise ToolError("Path is not a directory.")
        # Stop enumeration too: very large directories should not allocate unbounded memory.
        entries: list[str] = []
        with os.scandir(resolved) as scan:
            for entry in scan:
                if protected_name(entry.name):
                    continue
                suffix = "@" if entry.is_symlink() else "/" if entry.is_dir() else ""
                entries.append(entry.name + suffix)
                if len(entries) == 201:
                    break
        truncated = len(entries) > 200
        output = "\n".join(sorted(entries[:200])) or "(empty directory)"
        if truncated:
            output += "\n[Listing truncated at 200 entries.]"
        return bounded(output)

    def _refuse_first_shrinking_write(self, path, resolved, old, content, can_edit):
        """A model sometimes sends write_file only the part it changed, deleting the rest.

        In long sessions this was the usual start of a collapse: a 240-line module replaced
        by 42 lines. The first such write is refused with the reason. The same call sent
        again goes through, so a deliberate replacement is still possible.
        """
        before, after = len(old.splitlines()), len(content.splitlines())
        if before < SHRINK_GUARD_LINES or after * 2 >= before:
            return
        key = (resolved, hashlib.sha256(content.encode("utf-8")).hexdigest())
        if key in self.shrink_refused:
            return
        self.shrink_refused.add(key)
        advice = (
            "To change part of the file, use edit_file."
            if can_edit
            else "Send the complete file, including the lines that stay the same."
        )
        raise ToolError(
            f"write_file replaces the whole file: this would cut {path} from {before} lines to "
            f"{after} and delete the rest. {advice} To "
            "replace the whole file on purpose, send the same write_file call again."
        )

    def prepare_write(
        self, path: str, content: str, *, whole_file: bool = False, can_edit: bool = True
    ) -> PendingWrite:
        resolved = self.resolve(path)
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ToolError("Write exceeds the 16 MiB limit.")
        old = ""
        expected = None
        if resolved.exists():
            raw = self._read(resolved)
            expected = hashlib.sha256(raw).hexdigest()
            if self.read_hashes.get(resolved) != expected:
                raise ToolError(
                    "Read the file with read_file before overwriting it; it may have changed."
                )
            old = raw.decode("utf-8")
            if whole_file:
                self._refuse_first_shrinking_write(path, resolved, old, content, can_edit)
        diff = unified_diff(
            old.splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=f"a/{path}" if expected else "/dev/null",
            tofile=f"b/{path}",
        )
        return PendingWrite(path, content, expected, diff, resolved, before=old)

    def _proposal(self, pending: PendingWrite):
        """Current and proposed lines plus the change groups a unified diff shows."""
        old = ""
        if pending.expected_hash is not None:
            raw = self._read(pending.resolved_path)
            if hashlib.sha256(raw).hexdigest() != pending.expected_hash:
                raise ToolError("File changed while waiting for approval. Read it again.")
            old = raw.decode("utf-8")
        before, after = old.splitlines(keepends=True), pending.content.splitlines(keepends=True)
        matcher = difflib.SequenceMatcher(None, before, after)
        # Grouping shortens the first and last entry of the matcher's own list.
        opcodes = list(matcher.get_opcodes())
        return before, after, opcodes, list(matcher.get_grouped_opcodes(3))

    def hunk_count(self, pending: PendingWrite) -> int:
        return len(self._proposal(pending)[3])

    def select_hunks(self, pending: PendingWrite, selected) -> PendingWrite:
        """The same write restricted to the chosen hunks, numbered as the diff shows them."""
        before, after, opcodes, groups = self._proposal(pending)
        if (
            not isinstance(selected, list)
            or not selected
            or len(set(selected)) != len(selected)
            or any(type(i) is not int or not 0 <= i < len(groups) for i in selected)
        ):
            raise ToolError("Choose one or more of the listed changes.")
        if len(selected) == len(groups):
            return pending
        owner = {
            tuple(op[1:]): index
            for index, group in enumerate(groups)
            for op in group
            if op[0] != "equal"
        }
        lines = []
        for tag, i1, i2, j1, j2 in opcodes:
            if tag != "equal" and owner[(i1, i2, j1, j2)] in selected:
                lines += after[j1:j2]
            else:
                lines += before[i1:i2]
        content = "".join(lines)
        diff = unified_diff(
            before,
            lines,
            fromfile=f"a/{pending.path}" if pending.expected_hash else "/dev/null",
            tofile=f"b/{pending.path}",
        )
        return PendingWrite(
            pending.path, content, pending.expected_hash, diff, pending.resolved_path
        )

    def apply_write(self, pending: PendingWrite) -> str:
        resolved = self.resolve(pending.path)
        if resolved != pending.resolved_path:
            raise ToolError("File path changed while waiting for approval. Read it again.")
        actual = hashlib.sha256(self._read(resolved)).hexdigest() if resolved.exists() else None
        if actual != pending.expected_hash:
            raise ToolError(
                "File changed while waiting for approval. Read it again before writing."
            )
        mode = (resolved.stat().st_mode & 0o777) if resolved.exists() else 0o644
        resolved.parent.mkdir(parents=True, exist_ok=True)
        # Replace atomically so a failed write cannot leave a half-written file.
        fd, temporary = tempfile.mkstemp(prefix=".smok-write-", dir=resolved.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(pending.content.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, resolved)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        # The model knows the exact bytes it just supplied. Keep that version as
        # observed so a follow-up edit does not require an otherwise redundant
        # read. prepare_write/apply_write still reject any intervening change;
        # hooks and context resets continue to invalidate this knowledge.
        self.read_hashes[resolved] = hashlib.sha256(pending.content.encode("utf-8")).hexdigest()
        if pending.edit is None:
            # A whole-file or partly accepted write: the earlier edits no longer describe it.
            self.applied_edits.pop(resolved, None)
        elif len(pending.edit[0]) + len(pending.edit[1]) <= EDIT_MEMORY_CHARS:
            history = self.applied_edits.setdefault(resolved, [])
            history.append(pending.edit)
            del history[:-EDIT_MEMORY]
        return f"Wrote {len(pending.content.encode('utf-8'))} bytes to {pending.path}."

    def _replaced_earlier(self, path, resolved, content, old_text, new_text):
        """Say what an earlier edit put where old_text used to be.

        The most common miss in long sessions: a model revises its own change but sends the
        text the file had before that change, even after reading the file again. Replaying
        the remembered edits on old_text gives the text that stands there now, which is the
        old_text it needs. The result is used only if the file really contains it.
        """
        history = self.applied_edits.get(resolved, [])
        for start, (first, _) in enumerate(history):
            if first not in old_text:
                continue
            current = old_text
            for before, after in history[start:]:
                if before in current:
                    current = current.replace(before, after, 1)
            if current == old_text or current not in content:
                continue
            if not current.strip():
                return (
                    f"old_text is not in {path} any more: an earlier edit_file call removed it. "
                    "Read that part of the file again before editing it."
                )
            lines = ""
            if content.count(current) == 1:
                top = content[: content.find(current)].count("\n") + 1
                bottom = top + len(current.rstrip("\n").split("\n")) - 1
                lines = f" at line {top}" if top == bottom else f" at lines {top}-{bottom}"
            if current == new_text and (old_text, new_text) in history[start:]:
                return (
                    "This edit is already applied: an earlier edit_file call made the same "
                    f"change, and {path} has new_text{lines}. Sending it again changes "
                    "nothing. If a check still fails, it fails with this change in place."
                )
            if len(current.split("\n")) > QUOTED_TEXT_LINES:
                # All of it again, with one line changed, was answered with the same edit.
                changed = (
                    f"old_text is not in {path} any more: an earlier edit_file call changed it."
                )
                if told := edit_hints.explain(path, content, old_text, new_text, opening=changed):
                    return told
            if len(current) > QUOTED_TEXT_CHARS:
                place = f" ({lines.strip()[3:]})" if lines else ""
                return (
                    f"old_text is not in {path} any more: an earlier edit_file call changed "
                    f"it. Read that place again{place} and take old_text from what is "
                    "there now."
                )
            return (
                f"old_text is not in {path} any more: an earlier edit_file call changed it. "
                f"That place now reads{lines}:\n{current}"
                + ("" if current.endswith("\n") else "\n")
                + "Send the edit again with this text as old_text."
            )
        return ""

    @staticmethod
    def _separator_space(content, old_text, new_text):
        """Name the mistake of copying the space after "|" in read_file output.

        A model that does this sends every line with one space too many, blank lines as a
        single space, and repeats it: in one recorded session no edit matched for three
        prompts. "Include more context" does not help; saying what is wrong might.
        """

        def indent(text):
            line = next((line for line in text.split("\n") if line.strip()), "")
            return len(line) - len(line.lstrip(" "))

        lines = old_text.split("\n")
        trimmed = "\n".join(line[1:] if line.startswith(" ") else line for line in lines)
        if trimmed == old_text or content.count(trimmed) != 1:
            return ""
        sent = indent(old_text)
        where = (
            f": its first line starts with {sent} spaces and the file's starts with {sent - 1}"
            if sent
            else ""
        )
        both = "old_text and new_text" if indent(new_text) == sent else "old_text"
        return (
            "old_text was not found, but it matches once with one leading space removed from "
            f"every line{where}. read_file shows a line as `number | text`, and the space "
            "after `|` is not part of the line. Send the edit again with that space removed "
            f"from every line of {both}."
        )

    @staticmethod
    def _empty_lines(path, content, old_text, new_text):
        """Name the mistake of an old_text that differs from the file only on empty lines.

        read_file shows an empty line as `2 | `, and a model copies that space with it. It sent
        the same edit up to the step limit, or rewrote the whole file with those spaces in it.
        Showing the line as `2 |` is no way out: the model then left the empty line out.
        """
        lines = old_text.split("\n")
        if not old_text.strip() or any(line not in content for line in lines if line.strip()):
            return ""
        spaces = r"[ \t]*"
        # Nothing before the first line break or after the last is not an empty line.
        pattern = [
            re.escape(line)
            if line.strip(" \t") or not line and index in (0, len(lines) - 1)
            else spaces
            for index, line in enumerate(lines)
        ]
        search = re.compile("\n".join(pattern))
        found = search.search(content) if spaces in pattern else None
        if not found or search.search(content, found.start() + 1):
            return ""
        there = [
            actual
            for sent, actual in zip(lines, found.group().split("\n"), strict=True)
            if sent != actual
        ]
        message = "old_text was not found, but it differs from the file only in its empty lines. "
        one = len(there) == 1
        if any(there):
            holds = "one of them holds" if one else f"{len(there)} of them hold"
            return message + (
                f"In {path}, {holds} other spaces or tabs than in old_text. Send the edit again "
                "with a shorter old_text that leaves the empty lines out."
            )
        have = "One of them has" if one else f"{len(there)} of them have"
        both = any(line and not line.strip() for line in new_text.split("\n"))
        return message + (
            f"{have} spaces in old_text, and in {path} there is nothing on them. Send the edit "
            f"again without those spaces{', in old_text and in new_text' if both else ''}."
        )

    def prepare_edit(self, path: str, old_text: str, new_text: str) -> PendingWrite:
        if not old_text:
            raise ToolError("old_text must not be empty. Use write_file to create a file.")
        resolved = self.resolve(path)
        content = self._read(resolved).decode("utf-8")
        first = content.find(old_text)
        repeated = first != -1 and content.find(old_text, first + 1) != -1
        if first == -1 or repeated:
            hint = (
                ""
                if repeated
                else self._empty_lines(path, content, old_text, new_text)
                or self._separator_space(content, old_text, new_text)
                or self._replaced_earlier(path, resolved, content, old_text, new_text)
                or edit_hints.explain(path, content, old_text, new_text)
                or f"old_text was not found in {path}, and no lines there are close to it. Read "
                "the file again and copy the lines to change from it. Check that it is the right "
                "file."
            )
            raise ToolError(
                hint
                or "old_text must match exactly once; found multiple matches. Include more context."
            )
        if old_text == new_text:
            raise ToolError("old_text and new_text are identical; no edit is needed.")
        pending = self.prepare_write(path, content.replace(old_text, new_text, 1))
        return replace(pending, edit=(old_text, new_text))
