import fcntl
import hashlib
import json
import os
import stat

import pytest

from smok.gui.context_observations import (
    MAX_CACHE_BYTES,
    MAX_ENTRIES,
    TTL_SECONDS,
    ContextObservations,
)

KEY = "a" * 64
LIMITS = {
    "runtime_context_tokens": 1_000_000,
    "runtime_source": "Claude Code result: contextWindow",
    "max_output_tokens": 128_000,
    "output_source": "Claude Code result: maxOutputTokens",
}


def write_cache(root, value):
    path = root / ".smok" / "context-observations.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    return path


def test_observation_survives_new_instance_with_same_verified_identity(tmp_path):
    assert ContextObservations(tmp_path, clock=lambda: 100).record(KEY, LIMITS)
    assert ContextObservations(tmp_path, clock=lambda: 101).load(KEY) == LIMITS
    assert ContextObservations(tmp_path, clock=lambda: 101).load("b" * 64) == {}
    path = tmp_path / ".smok" / "context-observations.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_load_does_not_create_state_or_mutate_data(tmp_path):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.load(KEY) == {}
    assert not (tmp_path / ".smok").exists()
    assert cache.record(KEY, LIMITS)
    path = tmp_path / ".smok" / "context-observations.json"
    original = path.read_bytes()
    result = cache.load(KEY)
    result["runtime_context_tokens"] = 2048
    assert cache.load(KEY) == LIMITS
    assert path.read_bytes() == original


@pytest.mark.parametrize("key", [None, "", "private@example.test", "a" * 63, "a" * 65, "A" * 64])
def test_unknown_or_nonopaque_identity_never_reads_or_writes(tmp_path, key):
    cache = ContextObservations(tmp_path)
    assert cache.load(key) == {}
    assert not cache.record(key, LIMITS)
    assert not (tmp_path / ".smok").exists()


@pytest.mark.parametrize("elapsed", [TTL_SECONDS, TTL_SECONDS + 1, -1])
def test_expired_or_future_observation_is_unusable(tmp_path, elapsed):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.record(KEY, LIMITS)
    assert ContextObservations(tmp_path, clock=lambda: 100 + elapsed).load(KEY) == {}


def test_last_in_ttl_remains_usable_and_fresh_record_replaces_expired(tmp_path):
    assert ContextObservations(tmp_path, clock=lambda: 100).record(KEY, LIMITS)
    assert ContextObservations(tmp_path, clock=lambda: 99 + TTL_SECONDS).load(KEY) == LIMITS
    cache = ContextObservations(tmp_path, clock=lambda: 100 + TTL_SECONDS)
    assert cache.record("b" * 64, LIMITS)
    assert (
        KEY
        not in json.loads((tmp_path / ".smok" / "context-observations.json").read_text())["entries"]
    )


@pytest.mark.parametrize(
    "content",
    [
        "broken json",
        "[]",
        "null",
        '{"version":true,"entries":{}}',
        '{"version":2,"entries":{}}',
        '{"version":1,"entries":[]}',
        " " * (MAX_CACHE_BYTES + 1),
        "[" * 2000,
    ],
)
def test_corrupt_or_oversized_cache_is_miss_and_fresh_record_repairs(tmp_path, content):
    path = write_cache(tmp_path, content)
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.load(KEY) == {}
    assert path.read_text() == content
    assert cache.record(KEY, LIMITS)
    assert cache.load(KEY) == LIMITS


@pytest.mark.parametrize("observed", [None, "100", True, float("nan"), float("inf"), -1, 10**1000])
def test_invalid_timestamp_is_miss(tmp_path, observed):
    write_cache(
        tmp_path, {"version": 1, "entries": {KEY: {"observed_at": observed, "limits": LIMITS}}}
    )
    assert ContextObservations(tmp_path, clock=lambda: 100.0).load(KEY) == {}


def test_cache_cannot_persist_arbitrary_text_or_derived_working_limits(tmp_path):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.record(
        KEY,
        {
            **LIMITS,
            "runtime_source": "https://private@example.test/SECRET",
            "max_output_tokens": True,
            "output_source": "SECRET",
            "model_max_tokens": "1000000",
            "runtime_configured_tokens": 1 << 40,
            "working_tokens": 65536,
            "effective_context_percent": 95,
            "prompt": "SECRET",
            "email": "private@example.test",
        },
    )
    assert cache.load(KEY) == {"runtime_context_tokens": 1_000_000, "effective_context_percent": 95}
    contents = (tmp_path / ".smok" / "context-observations.json").read_text()
    assert "SECRET" not in contents and "private@example.test" not in contents
    assert "working_tokens" not in contents and "prompt" not in contents


@pytest.mark.parametrize(
    "metadata", [None, [], {}, {"runtime_context_tokens": 512}, {"max_output_tokens": False}]
)
def test_invalid_capacity_does_not_write(tmp_path, metadata):
    assert not ContextObservations(tmp_path).record(KEY, metadata)
    assert not (tmp_path / ".smok").exists()


def test_cached_rows_are_resanitized_on_load(tmp_path):
    write_cache(
        tmp_path,
        {
            "version": 1,
            "entries": {
                KEY: {
                    "observed_at": 100,
                    "limits": {**LIMITS, "prompt": "PRIVATE", "output_source": "PRIVATE"},
                }
            },
        },
    )
    limits = ContextObservations(tmp_path, clock=lambda: 101).load(KEY)
    assert limits == {key: value for key, value in LIMITS.items() if key != "output_source"}


@pytest.mark.parametrize(
    "source, maximum_field, default_field",
    [
        ("Installed Codex model catalog", "max_context_window", "context_window"),
        ("Codex model/list", "maxContextWindow", "contextWindow"),
    ],
)
def test_codex_maximum_and_default_remain_distinct_in_cache(
    tmp_path, source, maximum_field, default_field
):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    reported = {
        "model_max_tokens": 872_000,
        "model_max_source": f"{source}: {maximum_field}",
        "runtime_configured_tokens": 272_000,
        "runtime_configured_source": f"{source}: {default_field}",
        "effective_context_percent": 95,
    }
    assert cache.record(
        KEY, {**reported, "requested_context_tokens": 872_000, "working_tokens": 828_400}
    )
    assert cache.load(KEY) == reported


@pytest.mark.parametrize(
    "target", [".smok", "context-observations.json", "context-observations.lock"]
)
def test_symlinks_are_not_followed(tmp_path, target):
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("private")
    if target == ".smok":
        (tmp_path / ".smok").symlink_to(outside, target_is_directory=True)
    else:
        (tmp_path / ".smok").mkdir()
        (tmp_path / ".smok" / target).symlink_to(sentinel)
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.load(KEY) == {}
    assert not cache.record(KEY, LIMITS)
    assert sentinel.read_text() == "private"
    assert sorted(path.name for path in outside.iterdir()) == ["sentinel"]


def test_lock_contention_skips_record_without_waiting_or_losing_existing(tmp_path):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.record(KEY, LIMITS)
    with (tmp_path / ".smok" / "context-observations.lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert not cache.record("b" * 64, LIMITS)
    assert cache.load(KEY) == LIMITS
    assert cache.load("b" * 64) == {}


@pytest.mark.parametrize("name", ["context-observations.json", "context-observations.lock"])
def test_nonregular_metadata_never_blocks(tmp_path, name):
    (tmp_path / ".smok").mkdir()
    os.mkfifo(tmp_path / ".smok" / name)
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    assert cache.load(KEY) == {}
    if name.endswith(".lock"):
        assert not cache.record(KEY, LIMITS)


def test_maximum_rows_evicts_oldest_and_keeps_new_observation(tmp_path):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    keys = [hashlib.sha256(str(i).encode()).hexdigest() for i in range(MAX_ENTRIES + 2)]
    for key in keys:
        assert cache.record(key, LIMITS)
    path = tmp_path / ".smok" / "context-observations.json"
    assert len(json.loads(path.read_text())["entries"]) == MAX_ENTRIES
    assert path.stat().st_size <= MAX_CACHE_BYTES
    assert cache.load(keys[-1]) == LIMITS


def test_byte_bound_evicts_rows_with_larger_metadata(tmp_path):
    cache = ContextObservations(tmp_path, clock=lambda: 100)
    large = {
        **LIMITS,
        "model_max_tokens": 1_000_000,
        "model_max_source": f"Ollama /api/show: {'a' * 80}.context_length",
        "runtime_configured_tokens": 65536,
        "runtime_configured_source": "Ollama model parameter: num_ctx",
        "effective_context_percent": 95,
    }
    for i in range(MAX_ENTRIES):
        key = hashlib.sha256(str(i).encode()).hexdigest()
        assert cache.record(key, large)
    path = tmp_path / ".smok" / "context-observations.json"
    assert path.stat().st_size <= MAX_CACHE_BYTES
    assert len(json.loads(path.read_text())["entries"]) < MAX_ENTRIES
    assert cache.load(key) == large


def test_cache_with_too_many_rows_is_rejected(tmp_path):
    entries = {
        hashlib.sha256(str(i).encode()).hexdigest(): {
            "observed_at": 100,
            "limits": {"max_output_tokens": 1},
        }
        for i in range(MAX_ENTRIES + 1)
    }
    write_cache(tmp_path, {"version": 1, "entries": entries})
    key = next(iter(entries))
    assert ContextObservations(tmp_path, clock=lambda: 100).load(key) == {}
