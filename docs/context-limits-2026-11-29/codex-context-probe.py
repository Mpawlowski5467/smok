"""One explicitly authorized, tiny Codex subscription probe; no returned tools run.

Run with --run to consume one subscription request. This uses the unmodified Smok
adapter and fresh native account/catalog metadata. Only shapes and token counts
are written. The 1,024-token Smok reserve is not a provider-side completion cap.
"""

import argparse
import asyncio
import hashlib
import json
import shutil
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from smok.connections import native
from smok.gui.config import Configuration
from smok.models.context_limits import apply_context_limits
from smok.models.native_cli import NativeCLIAdapter
from smok.types import Message, Text

REPORT = Path(__file__).with_suffix(".json")
MARKER = "SMOK_CONTEXT_OK"


async def probe(report):
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("missing_cli")
    program = [str(await asyncio.to_thread(Path(executable).absolute))]
    with TemporaryDirectory(prefix="smok-context-probe-project-") as directory:
        project = Path(directory)
        async with asyncio.timeout(40):
            version = await native.inspect(program, project)
            catalog = await native.codex_bundled_models(program, project)
            rpc = await native.codex_open(program, project)
            try:
                account = await native.codex_account(rpc)
            finally:
                await rpc.close()
        if not account.get("authenticated") or account.get("auth_kind") != "subscription":
            raise RuntimeError("subscription_not_authenticated")
        if not account.get("context_identity"):
            raise RuntimeError("subscription_identity_unavailable")
        candidates = [
            row
            for row in catalog["models"]
            if row["context_limits"].get("model_max_tokens") == 872_000
            and row["context_limits"].get("runtime_configured_tokens") == 272_000
        ]
        if not candidates:
            raise RuntimeError("expected_catalog_capacity_unavailable")
        candidates.sort(
            key=lambda row: (
                row["id"] != "gpt-6.1-sol",
                not ("6.1" in row["id"] and "sol" in row["id"]),
                row.get("priority", 10000),
                row["id"],
            )
        )
        selected = candidates[0]
        settings = Configuration(project, load_keys=False)
        settings.set_context_identity("codex", account["context_identity"], version)
        base = replace(
            settings.resolve(f"native:codex:{selected['id']}"),
            timeout_seconds=60,
            max_output_tokens=1024,
            context_limits={},
        )
        config = apply_context_limits(base, selected["context_limits"])
        adapter = NativeCLIAdapter(config)
        report.update(
            cli_version=version,
            model=selected["id"],
            catalog_source=catalog["source"],
            subscription_authenticated=True,
            account_identity_bound=bool(config.context_identity),
            reported_model_max_tokens=config.context_limits["model_max_tokens"],
            reported_default_context_tokens=config.context_limits["runtime_configured_tokens"],
            effective_context_percent=config.context_limits["effective_context_percent"],
            working_tokens=config.context_window,
            requested_context_tokens=config.context_limits["requested_context_tokens"],
            smok_output_reserve_tokens=config.max_output_tokens,
            provider_output_cap_enforced=False,
            reasoning_effort="provider default",
            request_deadline_seconds=config.timeout_seconds,
        )
        with TemporaryDirectory(prefix="smok-context-command-preview-") as preview:
            command = adapter._command(program, {}, Path(preview), "Probe instructions", [])
            overrides = [command[i + 1] for i, value in enumerate(command) if value == "-c"]
            flags = [
                value.split("=", 1)[1]
                for value in overrides
                if value.startswith("model_context_window=")
            ]
            report["production_command_preview_context_overrides"] = [json.loads(x) for x in flags]
        before = await asyncio.to_thread(lambda: sorted(path.name for path in project.iterdir()))
        events, text = Counter(), ""
        report["inference_attempts"] = 1
        started = time.monotonic()
        try:
            async for event in adapter.stream(
                "Return only the requested short marker. Do not use tools or inspect any files.",
                [Message("user", [Text(f"Reply with exactly {MARKER} and nothing else.")])],
                [],
            ):
                events[event.type] += 1
                if event.type == "text_delta":
                    text += event.data.get("text", "")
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
            report["response_characters"] = len(text)
            report["response_sha256"] = hashlib.sha256(text.encode()).hexdigest()
            report["marker_matched"] = text.strip() == MARKER
            after = await asyncio.to_thread(lambda: sorted(path.name for path in project.iterdir()))
            report["temporary_project_unchanged"] = before == after
        report["passed"] = (
            report["marker_matched"]
            and report.get("stop_reason") == "stop"
            and not events.get("tool_call")
            and report["production_command_preview_context_overrides"] == [872_000]
            and report["working_tokens"] == 828_400
        )
        report["cli_accepted_context_override"] = report["passed"]
        report["observed_output_within_1024"] = (
            type(report.get("usage", {}).get("output_tokens")) is int
            and report["usage"]["output_tokens"] <= 1024
        )


async def main():
    report = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "inference_attempts": 0,
        "passed": False,
        "tools_executed": 0,
        "adapter_modified_or_subclassed": False,
        "scope": "Tiny marker request; validates command acceptance, not full-window capacity.",
        "privacy": "No prompt, response text, account fields, credentials or native stderr saved.",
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
