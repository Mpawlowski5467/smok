"""One authorized Claude subscription probe and real context-cache observation.

The production adapter runs in its empty temporary workspace with no tools. This
does not write user messages, journals, model selections or GUI settings. It may
write the normal private context cache/lock and this shape-only evidence report.
"""

import argparse
import asyncio
import hashlib
import json
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from smok.connections import ExternalConnections
from smok.gui.config import Configuration
from smok.journal import Journal
from smok.models.context_limits import apply_context_limits
from smok.models.native_cli import NativeCLIAdapter
from smok.state import state_path
from smok.types import Message, Text

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).with_suffix(".json")
SOURCE_SESSION = "20261129T223305Z-a91180cb"
MARKER = "SMOK_CONTEXT_OK"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def cache_entries(path):
    if not path.exists():
        return {}
    if path.stat().st_size > 128 * 1024:
        raise RuntimeError("existing_cache_oversized")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict) or not isinstance(value.get("entries"), dict):
        raise RuntimeError("existing_cache_invalid")
    return value["entries"]


async def probe(report):
    journal = state_path(ROOT, "sessions", SOURCE_SESSION + ".jsonl")
    _, state, _ = await asyncio.to_thread(Journal.read, journal, expand=False)
    selector = state.get("model") if isinstance(state, dict) else None
    if selector != "native:claude-code:opus":
        raise RuntimeError("latest_task_selector_changed")
    gui_path = state_path(ROOT, "gui.json")
    cache_path = state_path(ROOT, "context-observations.json")
    original_journal = await asyncio.to_thread(digest, journal)
    original_settings = await asyncio.to_thread(digest, gui_path)
    prior_entries = await asyncio.to_thread(cache_entries, cache_path)
    settings = Configuration(ROOT, load_keys=False)
    connections = ExternalConnections(ROOT)
    async with asyncio.timeout(40):
        status = await connections.status()
    account = next(
        (row for row in status.get("connections", []) if row.get("id") == "claude-code"), {}
    )
    if not account.get("authenticated") or account.get("auth_kind") != "subscription":
        raise RuntimeError("subscription_not_authenticated")
    settings.set_context_identity(
        "claude-code", account.get("context_identity"), account.get("version")
    )
    selected = settings.resolve(selector)
    if not selected.context_identity:
        raise RuntimeError("verified_context_identity_unavailable")
    config = apply_context_limits(
        replace(
            selected,
            timeout_seconds=60,
            max_output_tokens=1024,
            context_limits={**selected.context_limits, "configured_output_tokens": 1024},
        )
    )
    report.update(
        source_session=SOURCE_SESSION,
        selector=selector,
        cli_version=account.get("version"),
        account_identity_bound=True,
        subscription_authenticated=True,
        initial_working_tokens=config.context_window,
        context_mode=config.context_mode,
        smok_output_reserve_tokens=config.max_output_tokens,
        provider_output_cap_enforced=False,
        request_deadline_seconds=config.timeout_seconds,
        existing_cache_entries=len(prior_entries),
    )
    events, text, observed = Counter(), "", None
    started = time.monotonic()
    report["inference_attempts"] = 1
    try:
        async for event in NativeCLIAdapter(config).stream(
            "Return only the requested short marker. Do not use tools or inspect any files.",
            [Message("user", [Text(f"Reply with exactly {MARKER} and nothing else.")])],
            [],
        ):
            events[event.type] += 1
            if event.type == "text_delta":
                text += event.data.get("text", "")
            elif event.type == "model_context" and event.data.get("model") == selector:
                observed = event.data["context_limits"]
                report["resolved_model"] = event.data.get("resolved_model")
                report["observed_context_limits"] = observed
            elif event.type == "usage":
                report["usage"] = {
                    key: value
                    for key, value in event.data.items()
                    if key
                    in {
                        "input_tokens",
                        "output_tokens",
                        "cache_read_input_tokens",
                        "cache_creation_input_tokens",
                    }
                    and type(value) is int
                    and value >= 0
                }
            elif event.type == "stop":
                report["stop_reason"] = event.data.get("reason")
    finally:
        report["request_elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["event_counts"] = dict(events)
        report["marker_matched"] = text.strip() == MARKER
        report["response_characters"] = len(text)
        report["response_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        report["source_journal_unchanged"] = original_journal == await asyncio.to_thread(
            digest, journal
        )
        report["gui_settings_unchanged"] = original_settings == await asyncio.to_thread(
            digest, gui_path
        )
    if not report["marker_matched"] or report.get("stop_reason") != "stop" or observed is None:
        raise RuntimeError("marker_or_context_observation_missing")
    updated = apply_context_limits(
        config,
        {
            **config.context_limits,
            **{key: value for key, value in observed.items() if value is not None},
        },
    )
    settings.observe_context(updated, updated.context_limits)
    fresh = Configuration(ROOT, load_keys=False)
    before_identity = fresh.resolve(selector)
    fresh.set_context_identity("claude-code", account["context_identity"], account["version"])
    restored = fresh.resolve(selector)
    after_entries = await asyncio.to_thread(cache_entries, cache_path)
    key = fresh.context_key(restored)
    report.update(
        cache_observation_written=key in after_entries,
        cache_entries_after=len(after_entries),
        prior_cache_entries_preserved=all(
            existing == key or after_entries.get(existing) == value
            for existing, value in prior_entries.items()
        ),
        cache_unusable_before_identity_validation=(
            before_identity.context_limits.get("runtime_context_tokens") is None
        ),
        fresh_instance_runtime_context_tokens=restored.context_limits.get("runtime_context_tokens"),
        fresh_instance_working_tokens=restored.context_window,
        cache_key_matches_verified_route=key == settings.context_key(updated),
        observed_output_within_1024=report.get("usage", {}).get("output_tokens", 1025) <= 1024,
    )
    report["passed"] = all(
        (
            report["cache_observation_written"],
            report["prior_cache_entries_preserved"],
            report["cache_unusable_before_identity_validation"],
            report["fresh_instance_runtime_context_tokens"] == 1_000_000,
            report["cache_key_matches_verified_route"],
            report["source_journal_unchanged"],
            report["gui_settings_unchanged"],
            not events.get("tool_call"),
        )
    )


async def main():
    report = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "inference_attempts": 0,
        "passed": False,
        "tools_executed": 0,
        "adapter_modified_or_subclassed": False,
        "scope": (
            "Tiny marker request and verified real-cache recovery, not a full-window stress test."
        ),
        "privacy": (
            "No prompt, response text, account fields, opaque account hash or credentials saved."
        ),
    }
    try:
        await probe(report)
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        report["error_category"] = (
            str(exc)
            if type(exc) is RuntimeError
            else "deadline"
            if isinstance(exc, TimeoutError)
            else "native_request_or_setup_failed"
        )
    await asyncio.to_thread(REPORT.write_text, json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Consume one subscription request")
    if not parser.parse_args().run:
        parser.error("Pass --run only with authorization for a live subscription request.")
    raise SystemExit(asyncio.run(main()))
