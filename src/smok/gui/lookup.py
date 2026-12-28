"""Read-only lookups for the composer and sidebar: file paths and chat text search."""

import asyncio
import re
import shutil
import time
from datetime import UTC, datetime

from smok.journal import ID_PATTERN, Journal
from smok.process import capture
from smok.tools.search import EXCLUDES

MAX_PATHS = 20_000
SCAN_BYTES = 96 * 1024 * 1024
SCAN_SECONDS = 3.0
_listings: dict = {}


async def workspace_files(root, query="", limit=50):
    """Workspace-relative paths matching a typed fragment, best matches first.

    Uses ripgrep's file listing so ignore rules apply; the listing is reused for a few
    seconds because the composer asks on every keystroke.
    """
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("File query is too long.")
    limit = max(1, min(int(limit), 200))
    cached = _listings.get(root)
    if cached is None or time.monotonic() - cached[0] > 5:
        if not shutil.which("rg"):
            raise ValueError("File suggestions require ripgrep (rg).")
        argv = ["rg", "--no-config", "--no-require-git", "--hidden", "--files", "--color", "never"]
        for excluded in EXCLUDES:
            argv += ["--iglob", f"!**/{excluded}/**"]
        result = await capture(argv, root, seconds=5, limit=4 * 1024 * 1024)
        paths = result.output.decode("utf-8", errors="replace").splitlines()
        if result.truncated and paths:
            paths.pop()  # the final line may be cut mid-path
        cached = (time.monotonic(), sorted(paths[:MAX_PATHS]), result.truncated or result.timed_out)
        _listings[root] = cached
    needle = query.strip().casefold().lstrip("./")
    ranked = []
    for path in cached[1]:
        folded = path.casefold()
        name = folded.rsplit("/", 1)[-1]
        if not needle:
            rank = 3
        elif name.startswith(needle):
            rank = 0
        elif needle in name:
            rank = 1
        elif needle in folded:
            rank = 2
        elif _subsequence(needle, folded):
            rank = 4
        else:
            continue
        ranked.append((rank, len(path), path))
    ranked.sort()
    return {
        "paths": [path for _, _, path in ranked[:limit]],
        "more": len(ranked) > limit,
        "incomplete": cached[2] or len(cached[1]) >= MAX_PATHS,
    }


def _subsequence(needle, text):
    position = 0
    for character in needle:
        position = text.find(character, position) + 1
        if not position:
            return False
    return True


def _snippet(text, start, length, width=90):
    left = max(0, start - width)
    right = min(len(text), start + length + width)
    body = " ".join(text[left:right].split())
    return ("…" if left else "") + body + ("…" if right < len(text) else "")


def search_sessions(candidates, query, limit=30):
    """Case-insensitive text search over prompts and replies, newest chats first.

    `candidates` is [(root, journal path)]. Work is bounded by bytes and time; the
    result says when the scan stopped early. Tool output is not searched.
    """
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 200:
        raise ValueError("Search for 2–200 characters.")
    needle = query.strip().casefold()
    limit = max(1, min(int(limit), 100))
    ordered = []
    for root, path in candidates:
        try:
            if re.fullmatch(ID_PATTERN, path.stem) and not path.is_symlink():
                ordered.append((path.stat().st_mtime, root, path))
        except OSError:
            continue
    ordered.sort(key=lambda item: item[0], reverse=True)
    results, scanned, started, complete = [], 0, time.monotonic(), True
    for modified, root, path in ordered:
        if len(results) >= limit:
            break
        if scanned > SCAN_BYTES or time.monotonic() - started > SCAN_SECONDS:
            complete = False
            break
        try:
            title, matches = "New session", []
            reply = []

            def flush(reply=reply, matches=matches):
                text = "".join(reply)
                reply.clear()
                index = text.casefold().find(needle)
                if index >= 0 and len(matches) < 3:
                    matches.append(
                        {"role": "assistant", "text": _snippet(text, index, len(needle))}
                    )

            for segment in Journal.history_paths(path):
                first = True
                for item, size in Journal.records(segment, strict=segment != path):
                    scanned += size
                    kind, data = item.get("type"), item["data"]
                    if first:
                        first = False
                        if kind != "session_started" or data.get("workspace") != str(root):
                            raise ValueError("Session belongs to another workspace.")
                        title = data.get("title", title)
                    if data.get("worker"):
                        continue
                    if kind == "text_delta":
                        if sum(map(len, reply)) < 400_000:
                            reply.append(str(data.get("text", "")))
                        continue
                    flush()
                    if kind == "branch_created":
                        title = data.get("title", title)
                    elif kind == "turn_started" and not data.get("internal"):
                        prompt = str(data.get("prompt", ""))
                        if title == "New session":
                            title = prompt[:90]
                        index = prompt.casefold().find(needle)
                        if index >= 0 and len(matches) < 3:
                            matches.append(
                                {"role": "user", "text": _snippet(prompt, index, len(needle))}
                            )
            flush()
            if not matches and needle in str(title).casefold():
                matches.append({"role": "title", "text": str(title)[:180]})
            if matches:
                results.append(
                    {
                        "id": path.stem,
                        "title": " ".join(str(title).split())[:90] or "New session",
                        "updated": datetime.fromtimestamp(modified, UTC).isoformat(),
                        "matches": matches,
                    }
                )
        except (OSError, ValueError):
            continue
    return {"results": results, "complete": complete}


async def search_sessions_async(candidates, query, limit=30):
    return await asyncio.to_thread(search_sessions, candidates, query, limit)
