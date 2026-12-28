"""Small, private cache of reported model limits bound to a verified identity.

Callers construct the opaque key from the model route, freshly verified native
account identity and CLI version. A missing identity must never use this cache.
No conversation, account details, credentials or endpoints are persisted here.
"""

import fcntl
import json
import os
import re
import stat
import time

from smok.models.context_limits import token_limit
from smok.state import state_path, write_json

MAX_CACHE_BYTES = 128 * 1024
MAX_ENTRIES = 200
TTL_SECONDS = 24 * 60 * 60
_KEY = re.compile(r"[0-9a-f]{64}")
_NUMBERS = {
    "model_max_tokens": (1024, "model_max_source"),
    "runtime_context_tokens": (1024, "runtime_source"),
    "runtime_configured_tokens": (1024, "runtime_configured_source"),
    "max_output_tokens": (1, "output_source"),
}
_SOURCES = {
    "Claude Code result: contextWindow",
    "Claude Code result: maxOutputTokens",
    "Ollama /api/ps: loaded allocation",
    "Ollama model parameter: num_ctx",
    "Local runtime: loaded_context_length",
    "OpenRouter top_provider.context_length",
    "OpenRouter top_provider.max_completion_tokens",
    *(
        f"{prefix}: {field}"
        for prefix in ("Installed Codex model catalog", "Codex model/list")
        for field in (
            "max_context_window",
            "maxContextWindow",
            "context_window",
            "contextWindow",
            "max_output_tokens",
            "maxOutputTokens",
        )
    ),
    *(
        f"Model endpoint: {field}"
        for field in (
            "max_input_tokens",
            "inputTokenLimit",
            "input_token_limit",
            "context_length",
            "context_window",
            "max_context_length",
            "max_model_len",
            "max_tokens",
            "outputTokenLimit",
            "output_token_limit",
            "max_output_tokens",
            "max_completion_tokens",
        )
    ),
}


def _limits(value):
    """Keep only bounded capacities and known labels, never arbitrary source text."""
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, (minimum, source_key) in _NUMBERS.items():
        number = token_limit(value.get(key), minimum=minimum)
        if number is None:
            continue
        result[key] = number
        source = value.get(source_key)
        if isinstance(source, str) and (
            source in _SOURCES
            or re.fullmatch(r"Ollama /api/show: [A-Za-z0-9_-]{1,80}\.context_length", source)
        ):
            result[source_key] = source
    percent = value.get("effective_context_percent")
    if result and type(percent) is int and 1 <= percent <= 100:
        result["effective_context_percent"] = percent
    return result


def _timestamp(value):
    return type(value) in (int, float) and 0 <= value <= 253_402_300_799


class ContextObservations:
    """Best-effort cache: absence, expiry, corruption or contention is a miss."""

    def __init__(self, root, *, clock=time.time):
        self.root = root
        self.clock = clock

    def _read(self, now):
        if not _timestamp(now):
            return {}
        path = state_path(self.root, "context-observations.json")
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return {}
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return {}
            contents = stream.read(MAX_CACHE_BYTES + 1)
        if len(contents) > MAX_CACHE_BYTES:
            return {}
        try:
            data = json.loads(contents)
        except (ValueError, UnicodeError, RecursionError):
            return {}
        if (
            not isinstance(data, dict)
            or type(data.get("version")) is not int
            or data["version"] != 1
        ):
            return {}
        rows = data.get("entries")
        if not isinstance(rows, dict) or len(rows) > MAX_ENTRIES:
            return {}
        entries = {}
        for key, row in rows.items():
            if not isinstance(key, str) or not _KEY.fullmatch(key) or not isinstance(row, dict):
                continue
            observed = row.get("observed_at")
            if not _timestamp(observed) or not now - TTL_SECONDS < observed <= now:
                continue
            limits = _limits(row.get("limits"))
            if limits:
                entries[key] = {"observed_at": observed, "limits": limits}
        return entries

    def load(self, key):
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            return {}
        try:
            return self._read(self.clock()).get(key, {}).get("limits", {})
        except (OSError, ValueError):
            return {}

    def record(self, key, metadata):
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            return False
        limits = _limits(metadata)
        if not limits:
            return False
        try:
            now = self.clock()
            if not _timestamp(now):
                return False
            lock_path = state_path(self.root, "context-observations.lock")
            lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(
                lock_path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
            )
            with os.fdopen(descriptor, "wb") as lock:
                if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
                    return False
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                entries = self._read(now)
                entries[key] = {"observed_at": now, "limits": limits}
                ordered = sorted(
                    entries, key=lambda item: (entries[item]["observed_at"], item == key, item)
                )
                while len(entries) > MAX_ENTRIES:
                    del entries[ordered.pop(0)]
                data = {"version": 1, "entries": entries}
                while len(json.dumps(data, indent=2).encode("utf-8")) + 1 > MAX_CACHE_BYTES:
                    del entries[ordered.pop(0)]
                write_json(state_path(self.root, "context-observations.json"), data)
                return key in entries
        except (OSError, ValueError):
            return False
