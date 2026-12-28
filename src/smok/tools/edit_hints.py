"""What to say when the old_text of edit_file is almost, but not exactly, in the file.

"Include more context" sent a model back with the same edit over and over: it had already sent
the whole file, with one line wrong. These helpers name the lines that differ, and turn the
change it asked for into small edits that do match.
"""

import json
import os
from difflib import SequenceMatcher, get_close_matches

# Larger files and edits keep the plain answer; comparing them line by line takes too long.
MAX_FILE_LINES = 5000
MAX_EDIT_LINES = 400
# So many differences are named. More than that says "this is not the text" better than a list.
NAMED = 4
QUOTED_LINE = 160
# Small edits are offered up to this size; beyond it they are no help over the file itself.
SMALL_EDITS = 4
SMALL_EDIT_CHARS = 2000


def _quoted(line):
    return f"`{line[:QUOTED_LINE]}{'…' if len(line) > QUOTED_LINE else ''}`"


def _after(line):
    return f"after {_quoted(line)}" if line.strip() else "after an empty line"


def _numbers(top, bottom):
    return f"line {top}" if top == bottom else f"lines {top}-{bottom}"


def _listed(lines):
    """What some lines say: all of one, or the first and the last that say something."""
    filled = [_quoted(line) for line in lines if line.strip()]
    if not filled:
        return ""
    return filled[0] if len(filled) == 1 else f"from {filled[0]} to {filled[-1]}"


def _missing(lines, top):
    """Lines of the file that old_text leaves out."""
    if len(lines) == 1:
        return f"old_text leaves out line {top} of the file, which is {_listed(lines) or 'empty'}."
    numbers = _numbers(top, top + len(lines) - 1)
    return f"old_text leaves out {numbers} of the file ({_listed(lines) or 'empty'})."


def _extra(lines, before):
    """Lines of old_text that the file does not have there."""
    what = _listed(lines) or "an empty line"
    if len(lines) > 1:
        what = f"{len(lines)} lines ({_listed(lines) or 'empty'})"
    where = "at its start" if before is None else _after(before)
    return f"old_text has {what} {where}, and the file does not."


def _changed(mine, its, number):
    """One line of the file and the line old_text has in its place."""
    if not mine.strip() and not its.strip():
        if its:
            return f"Line {number} of the file has only spaces, and in old_text it is empty."
        return f"Line {number} of the file is empty, and in old_text it has spaces."
    if mine.strip() == its.strip() and "\t" not in mine + its:
        spaces = [len(text) - len(text.lstrip()) for text in (its, mine)]
        if spaces[0] != spaces[1]:
            return (
                f"Line {number} of the file, {_quoted(its.strip())}, starts with {spaces[0]} "
                f"spaces, and in old_text with {spaces[1]}."
            )
    # Of a very long line, such as a paragraph, the part from just before the difference.
    same = len(os.path.commonprefix([its, mine]))
    if same > QUOTED_LINE // 2:
        cut = same - QUOTED_LINE // 4
        its, mine = "…" + its[cut:], "…" + mine[cut:]
    there = _quoted(its) if its.strip() else "empty"
    return (
        f"Line {number} of the file is {there}, and old_text has "
        f"{_quoted(mine) if mine.strip() else 'an empty line'}."
    )


def differences(sent, there, top):
    """The lines of old_text that differ from the lines the file has from line ``top`` on."""
    found = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, sent, there, False).get_opcodes():
        if tag == "equal":
            continue
        both = min(i2 - i1, j2 - j1)
        for i, j in zip(range(i1, i1 + both), range(j1, j1 + both), strict=True):
            mine, its = sent[i], there[j]
            # The first and the last line of old_text may be parts of a line.
            part = (i == 0 and its.endswith(mine)) or (i == len(sent) - 1 and its.startswith(mine))
            if not part or not mine.strip():
                found.append(_changed(mine, its, top + j))
        if j2 - j1 > both:
            found.append(_missing(there[j1 + both : j2], top + j1 + both))
        elif i2 - i1 > both:
            before = sent[i1 + both - 1] if i1 + both else None
            found.append(_extra(sent[i1 + both : i2], before))
    return found


def closest(sent, lines):
    """The index range of the lines most like ``sent``, or None when nothing is close."""
    filled = [line for line in sent if line.strip()]
    if not filled or len(sent) > MAX_EDIT_LINES or len(lines) > MAX_FILE_LINES:
        return None
    # The longest run of equal lines shows where to look, then equal lines but for the spaces
    # around them, then one line that is nearly the same.
    for wanted, given in ((sent, lines), ([s.strip() for s in sent], [s.strip() for s in lines])):
        matcher = SequenceMatcher(lambda line: not line.strip(), wanted, given, False)
        run = matcher.find_longest_match(0, len(wanted), 0, len(given))
        if run.size:
            start = run.b - run.a
            break
    else:
        longest = max(filled, key=len)
        near = get_close_matches(longest, lines, 1, 0.75)
        if not near:
            return None
        start = lines.index(near[0]) - sent.index(longest)
    drift = 3 + len(sent) // 4
    low = max(0, start - drift)
    window = lines[low : start + len(sent) + drift]
    changes = SequenceMatcher(None, sent, window, False).get_opcodes()
    while changes and changes[0][0] == "insert":
        changes.pop(0)
    while changes and changes[-1][0] == "insert":
        changes.pop()
    _, i1, i2, j1, j2 = changes[0]
    first = max(j1, j2 - (i2 - i1)) if changes[0][0] == "replace" else j1
    tag, i1, i2, j1, j2 = changes[-1]
    last = min(j2, j1 + i2 - i1) if tag == "replace" and len(changes) > 1 else j2
    there = [line.strip() for line in window[first:last]]
    known = sum(1 for line in filled if line.strip() in there)
    if known * 2 < len(filled) and not (
        len(filled) == 1 and get_close_matches(filled[0], window[first:last], 1, 0.75)
    ):
        return None
    return low + first, low + last


def _one_edit(content, place, old, new, i1, i2, j1, j2):
    """The change of old[i1:i2] to new[j1:j2] with as few lines around it as make it unique.

    None means that the file has it already, False that it does not fit.
    """
    for before, after in ((0, 0), (1, 0), (0, 1), (1, 1), (2, 1), (1, 2), (2, 2)):
        low, high = max(0, i1 - before), min(len(old), i2 + after)
        first = "".join(old[low:high])
        start = content.find(first)
        if not first.strip() or content.count(first) != 1:
            continue
        if start not in place or start + len(first) > place.stop:
            continue  # In another function, for example.
        if start and content[start - 1] != "\n":
            continue  # A part of a line.
        second = "".join([*old[low:i1], *new[j1:j2], *old[i2:high]])
        # What it wants to add may be there: a line that old_text left out.
        there = content.find(second, max(0, start - len(second)), start + len(second))
        return None if len(second) > len(first) and -1 < there <= start else (first, second)
    added = "".join(new[j1:j2])
    if not "".join(old[i1:i2]).strip() and not added.strip():
        return None  # Only empty lines.
    return None if added.strip() and content.count(added) == 1 else False


def small_edits(content, place, old_text, new_text):
    """The change from old_text to new_text as edits of a few lines that each match once.

    Lines that old_text has wrong but new_text repeats are no part of the change, so an edit
    that only got its surroundings wrong comes out right. ``place`` holds the offsets where
    old_text is meant to be. Empty when the change is not certain.
    """
    old, new = old_text.splitlines(keepends=True), new_text.splitlines(keepends=True)
    edits = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, False).get_opcodes():
        if tag == "equal":
            continue
        parts = [_one_edit(content, place, old, new, i1, i2, j1, j2)]
        if parts == [False] and 1 < i2 - i1 == j2 - j1:
            # One wrong line among several: the others may still fit.
            lines = zip(range(i1, i2), range(j1, j2), strict=True)
            parts = [_one_edit(content, place, old, new, i, i + 1, j, j + 1) for i, j in lines]
        if False in parts:
            return []
        edits += [part for part in parts if part]
    changed, end = content, 0
    for first, second in edits:
        # Each on lines of its own, and still found once after the ones before it.
        if content.find(first) < end or changed.count(first) != 1:
            return []
        end = content.find(first) + len(first)
        changed = changed.replace(first, second, 1)
    size = sum(len(first) + len(second) for first, second in edits)
    if len(edits) > SMALL_EDITS or size > SMALL_EDIT_CHARS:
        return []
    return edits


def explain(path, content, old_text, new_text, *, opening=""):
    """Say how old_text differs from the closest place in the file, and what to send instead."""
    if "\r" not in old_text and old_text.replace("\n", "\r\n") in content:
        return (
            f"old_text differs from {path} only at the ends of its lines: the file ends them "
            "with \\r\\n, and old_text with \\n. Send the edit again with \\r\\n in old_text and "
            "in new_text."
        )
    sent = old_text.split("\n")
    if len(sent) > 1 and not sent[-1]:
        sent.pop()
    lines = content.removesuffix("\n").split("\n")
    place = closest(sent, lines)
    if place is None:
        return ""
    first, last = place
    found = differences(sent, lines[first:last], first + 1)
    if not found:
        return ""
    more = len(found) - NAMED
    text = opening or f"old_text was not found in {path}."
    text += f" The closest place is {_numbers(first + 1, last)}. It differs from old_text:\n"
    text += "\n".join(f"- {line}" for line in found[:NAMED])
    if more > 0:
        text += f"\n- and {more} more {'place' if more == 1 else 'places'}."
    start = sum(len(line) + 1 for line in lines[:first])
    end = start + sum(len(line) + 1 for line in lines[first:last])
    edits = small_edits(content, range(start, end), old_text, new_text)
    if not edits:
        return text + (
            "\nSend a shorter edit: only the lines that change, copied from the file as they are "
            "there. Use one edit_file call for each place that changes."
        )
    calls = "\n".join(
        json.dumps({"path": path, "old_text": a, "new_text": b}, ensure_ascii=False)
        for a, b in edits
    )
    shorter, them = (
        ("a shorter edit that matches", "this")
        if len(edits) == 1
        else ("shorter edits that match", "these")
    )
    return text + f"\nThe same change as {shorter} the file. Send {them} instead:\n{calls}"
