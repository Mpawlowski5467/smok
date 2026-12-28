"""Bounded journal projections for browsers, external CLI watchers, and snapshots."""

import fcntl
import json
import os
import re
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime

from smok.journal import ID_PATTERN, Journal
from smok.state import state_path, write_json
from smok.types import Event, messages_from_data, messages_to_data


def excerpt(value, limit=320):
    """Plain, bounded excerpts only; never serialize images or provider state."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value[: limit * 4].split())
    return text[:limit] + ("…" if len(text) > limit else "")


def plain(text, limit=1280):
    """An answer without its Markdown marks, for a place that shows a line or two of it."""
    if not isinstance(text, str):
        return ""
    code = []

    def keep(match):
        code.append(match[1])
        return f"\0{len(code) - 1}\0"

    text = re.sub(r"(?m)^\s*(?:```|~~~).*$", "", text[:limit].replace("\0", ""))
    # What stands between backticks is not Markdown, such as `__init__.py` or `*.md`.
    text = re.sub(r"`+([^`\n]+)`+", keep, text)
    # Its own line set a heading apart; in running text a full stop has to.
    text = re.sub(r"(?m)^\s*#{1,6}\s+(.*?[^\s.:!?])\s*$", r"\1.", text)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|>)\s+", "", text)
    text = re.sub(r"(?m)^\s*(?:-{3,}|\*{3,}|\|[-:| ]+\|)\s*$", "", text)
    text = re.sub(r"(?m)^(\s*)[-*+]\s+", r"\1• ", text)
    text = re.sub(r"!?\[([^\]\n]*)\]\([^)\s]*\)", r"\1", text)
    # The end of a long answer is cut off, so the closing mark can be missing.
    text = re.sub(r"(?m)(?<!\w)\*\*(?=\S)(.+?)(?:\*\*|$)", r"\1", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", text)
    return re.sub(r"\0(\d+)\0", lambda match: code[int(match[1])], text)


def task_name(text):
    """The first words of a request, as the name of a task. Marks for code only get in the way."""
    return excerpt(str(text or "").replace("`", ""), 90) or "New session"


def asked(task):
    """What was asked of several models, without the project's notes added for them."""
    return str(task or "").split("\n\nProject workbench")[0]


def session_projection(root, identifier):
    """Small sidebar projection without loading private image blobs or model calls."""
    if not re.fullmatch(ID_PATTERN, identifier):
        raise ValueError("Invalid session ID.")
    path = state_path(root, "sessions", identifier + ".jsonl")
    header, state, title = None, {}, "New session"
    request, reply, completion, turn_seen = "", "", None, False
    internal_seen, versions = False, 0
    outcomes, denied = deque(maxlen=3), {}
    for segment in Journal.history_paths(path):
        first = True
        for item, _ in Journal.records(segment, strict=segment != path):
            kind, data = item.get("type"), item["data"]
            if first:
                if (
                    kind != "session_started"
                    or data.get("workspace") != str(root)
                    or data.get("id") != identifier
                ):
                    raise ValueError("Session belongs to another workspace.")
                first = False
                header = data
                title = data.get("title", title)
            if data.get("worker"):
                continue
            if kind == "session_state":
                state = data
            elif kind == "branch_created":
                title = data.get("title", "Branched session")
            elif kind == "turn_started" and data.get("internal"):
                internal_seen = True
            elif kind == "turn_started":
                request, reply, completion, turn_seen = (
                    excerpt(data.get("prompt")),
                    "",
                    "running",
                    True,
                )
                outcomes.clear()
                versions = 0
                if title == "New session":
                    title = request
            elif kind == "council_started":
                request, reply, completion = excerpt(asked(data.get("task"))), "", "running"
                outcomes.clear()
                turn_seen, versions = True, 0
                if title == "New session":
                    title = request
            elif kind == "council_finished":
                candidates = [row for row in data.get("candidates", []) if isinstance(row, dict)]
                # Something to pick from, as long as one of them passed the check.
                if any((row.get("check") or {}).get("ok") for row in candidates):
                    versions = len(candidates)
            elif kind == "candidate_accepted":
                versions = 0
            elif kind == "text_delta":
                reply = (reply + str(data.get("text", "")))[:1280]
            elif kind == "tool_call":
                # The next assistant text is a new message after its tool work.
                reply = ""
            elif kind == "permission_resolved" and data.get("approved") is False:
                denied[str(data.get("id"))] = "unanswered" if data.get("unanswered") else "denied"
            elif kind == "tool_result":
                # The model gets a refusal as an error, but nothing went wrong.
                refused = data.get("is_error") and denied.get(str(data.get("id")))
                outcomes.append(
                    {
                        "tool": excerpt(data.get("name"), 60),
                        "status": refused or ("error" if data.get("is_error") else "completed"),
                    }
                )
            elif kind == "turn_finished":
                completion = excerpt(data.get("reason"), 60)
            elif kind == "error":
                completion = "error"
    state_request, state_reply = "", ""
    for message in state.get("messages", [])[-40:]:
        role = message.get("role")
        text = " ".join(
            excerpt(plain(block.get("text")) if role == "assistant" else block.get("text"))
            for block in message.get("content", [])[:16]
            if block.get("type") == "text"
        )
        if role == "user" and text:
            state_request, state_reply = excerpt(text), ""
        elif role == "assistant" and text:
            state_reply = excerpt(text)
    if not turn_seen:
        # A rotated/compacted journal may only retain its conversation checkpoint.
        request, reply = state_request, state_reply
    elif completion != "running" and request == state_request and state_reply:
        # Completed turns use the final persisted answer, after any narrated tool work.
        reply = state_reply
    else:
        reply = excerpt(plain(reply))
    if header is None:
        raise ValueError("Missing session header.")
    return {
        "id": identifier,
        "title": task_name(title),
        "model": state.get("model"),
        "resumable": header.get("schema_version") in {2, 3} and bool(state),
        "turns": state.get("turns", 0),
        # From a comparison that nobody has picked from yet.
        "versions": versions,
        "updated": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
        # A team worker's own session holds only internal turns; it is not a user chat.
        "worker": internal_seen and not turn_seen,
        "summary": {
            "request": request,
            "reply": reply,
            "outcomes": list(outcomes),
            "completion": completion,
        },
    }


@contextmanager
def inactive_journal(root, identifier):
    """Hold both supported writer locks without opening or changing the journal."""
    if not re.fullmatch(ID_PATTERN, identifier):
        raise ValueError("Invalid session ID.")
    descriptors = []
    try:
        for suffix, flags in ((".lock", os.O_RDWR | os.O_CREAT), (".jsonl", os.O_RDONLY)):
            descriptor = os.open(
                state_path(root, "sessions", identifier + suffix), flags | os.O_NOFOLLOW, 0o600
            )
            descriptors.append(descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ValueError(
                    "This chat is open in another Smok process. "
                    "Close it there before moving it to Trash."
                ) from exc
        yield
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


class SessionTrash:
    """Reversible local visibility metadata; session journals stay untouched."""

    def __init__(self, root):
        self.root = root

    def read(self):
        path = state_path(self.root, "gui-session-trash.json")
        if not path.exists():
            return {}
        if path.stat().st_size > 1_000_000:
            raise ValueError("Chat Trash metadata exceeds its size limit.")
        value = json.loads(path.read_text())
        if not isinstance(value, dict) or any(
            not re.fullmatch(ID_PATTERN, key) or not isinstance(stamp, str) or len(stamp) > 40
            for key, stamp in value.items()
        ):
            raise ValueError("Invalid chat Trash metadata.")
        return value

    def contains(self, identifier):
        return identifier in self.read()

    def set(self, identifier, trashed):
        if not re.fullmatch(ID_PATTERN, identifier):
            raise ValueError("Invalid session ID.")
        path = state_path(self.root, "gui-session-trash.json")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(
            state_path(self.root, "gui-session-trash.lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(
                    "Chat Trash is being updated in another window. Try again."
                ) from exc
            data = self.read()
            if trashed:
                data.setdefault(identifier, datetime.now(UTC).isoformat())
            else:
                data.pop(identifier, None)
            if len(json.dumps(data).encode()) > 1_000_000:
                raise ValueError("Chat Trash is full. Restore a chat before adding another.")
            write_json(path, data)
            return {"id": identifier, "trashed": trashed, "trashed_at": data.get(identifier)}
        finally:
            os.close(descriptor)


def append_event(events, event):
    item = event.to_dict() if isinstance(event, Event) else event
    if item["type"] in {"text_delta", "reasoning_delta"}:
        if (
            events
            and events[-1]["type"] == item["type"]
            and events[-1]["data"].get("worker") == item["data"].get("worker")
            and events[-1]["data"].get("kind") == item["data"].get("kind")
        ):
            events[-1] = {
                **item,
                "data": {
                    **item["data"],
                    "text": (events[-1]["data"]["text"] + item["data"]["text"])[-100_000:],
                },
            }
            return
    events.append(item)


def journal_view(root, identifier, *, checkpoint=None, private=False, window=400):
    if not re.fullmatch(ID_PATTERN, identifier):
        raise ValueError("Invalid session ID.")
    path = state_path(root, "sessions", identifier + ".jsonl")
    events, state, selected = deque(maxlen=window), None, None
    finished = None
    title, count = "New session", 0
    paths = Journal.history_paths(path)
    for segment in paths:
        segment_first = True
        for item, _ in Journal.records(segment, strict=segment != path):
            kind, data = item.get("type"), item["data"]
            if segment_first and (
                kind != "session_started"
                or data.get("workspace") != str(root)
                or data.get("id") != identifier
            ):
                raise ValueError("Session belongs to another workspace.")
            segment_first = False
            count += 1
            if kind == "session_started" and title == "New session":
                title = data.get("title", title)
            if kind == "session_state":
                state = data
                if finished == checkpoint and selected is None:
                    selected = data
                continue
            if kind == "checkpoint_finished":
                finished = data.get("id")
            if kind == "branch_created":
                title = task_name(data.get("title", "Branched session"))
            if kind == "turn_started" and not data.get("internal") and title == "New session":
                title = task_name(data.get("prompt"))
            append_event(events, Journal.expand(root, item))
    state = selected if checkpoint is not None else state
    if state:
        state = Journal.expand(root, state)
        parsed = messages_from_data(state.get("messages"))
        if not private:
            state = {**state, "messages": messages_to_data(parsed)}
    info = path.stat()
    return {
        "id": identifier,
        "title": title,
        "state": state,
        "events": list(events),
        "record_count": count,
        "journal_revision": f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}",
        "truncated_events": count > window
        or bool(next(Journal.records(path))[0]["data"].get("segment")),
    }


def share_projection(view, *, include_tools=False):
    # Sharing is deliberately an explicit text export. No image bytes, keys, pins,
    # workspace paths, approval grants, raw events, or artifact URLs are exported.
    messages = []
    for message in (view.get("state") or {}).get("messages", []):
        blocks = []
        for b in message["content"]:
            if b["type"] == "text":
                blocks.append({"type": "text", "text": b["text"]})
            elif b["type"] == "image":
                blocks.append({"type": "text", "text": "[Image omitted from share]"})
            elif include_tools and b["type"] in {"tool_call", "tool_result"}:
                blocks.append(b)
        if blocks:
            messages.append({"role": message["role"], "content": blocks})
    result = {"title": view["title"], "messages": messages, "read_only": True}
    if len(json.dumps(result).encode()) > 2_000_000:
        raise ValueError("Share exceeds 2 MB; shorten the session first.")
    return result
