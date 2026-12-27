"""What a file change would take away, so that it can be said and asked about.

"Always allow this file" is said with small edits in mind. A model that replaces one
method with another deletes the first without a word, and a saved rule would let that
through unseen.
"""

from collections import Counter

from smok.repo_map import definitions

MANY_LINES = 20
MAX_NAMES = 20


def removal_words(removes, path):
    """One sentence for a person about what is lost."""
    names = removes["names"]
    if not names:
        return f"This makes {path} {removes['lines']} lines shorter."
    shown, rest = names[:3], len(names) - 3 + removes["more"]
    if rest > 0:
        return f"This removes {', '.join(shown)} and {rest} more from {path}."
    listed = " and ".join(filter(None, [", ".join(shown[:-1]), shown[-1]]))
    return f"This removes {listed} from {path}."


def removals(suffix, before, after):
    """The functions and classes that would be gone, or None when little is lost.

    A renamed function counts: what still uses the old name breaks just the same. Where
    the language is not known, or nothing named is lost, the number of lines decides.
    """
    gone = Counter(definitions(suffix, before))
    gone.subtract(definitions(suffix, after))
    names = [name for name, count in gone.items() if count > 0]
    lines = len(before.splitlines()) - len(after.splitlines())
    if not names and lines < MANY_LINES:
        return None
    return {"names": names[:MAX_NAMES], "more": max(0, len(names) - MAX_NAMES), "lines": lines}
