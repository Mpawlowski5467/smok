"""Bounded, local-only tool/context smoke test; run with the project's Python.

Each selected installed model gets a fresh temporary marker file and only a
read_file tool restricted to that file. No downloads or configuration writes.
The JSON evidence contains metadata, request shape and outcome flags, not model
reasoning or user content. Maximum inference is 3 x 512 output tokens and 90s
per model. Temporary workspaces are removed on completion.
"""

import argparse
import asyncio
import hashlib
import json
import tempfile
import time
import uuid
from collections import Counter
from contextlib import aclosing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx

from smok.models.context_limits import apply_context_limits, ollama_context_limits
from smok.models.ollama import OllamaAdapter
from smok.models.profiles import resolve_model
from smok.types import Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec

BASE_URL = "http://127.0.0.1:11434"
SELECTIONS = (("gemma4:26b", 8192), ("qwen2.5-coder:3b", 16384))
MODEL_SECONDS = 90
MAX_CALLS = 3
MAX_OUTPUT = 512
SYSTEM = (
    "This is a small read-only file-tool test. Use read_file to read marker.txt. "
    "After receiving the tool result, reply with exactly that file's contents. "
    "Do not infer or invent file contents. No other tools or files are available."
)
PROMPT = "Read marker.txt with the read_file tool, then return its exact contents."
REMINDER = (
    PROMPT + " Use the actual structured read_file function call now, with path marker.txt. "
    "Do not print code, JSON, an example, or an explanation of a tool call. "
    "The file contents are unknown until the tool responds. "
    "After receiving the real tool result, return exactly its contents."
)
TOOL = ToolSpec(
    "read_file",
    "Read the test project's marker.txt file; no other paths are allowed.",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "enum": ["marker.txt"]}},
        "required": ["path"],
        "additionalProperties": False,
    },
)


async def metadata(client, route, payload=None):
    async with asyncio.timeout(5):
        response = (
            await client.get(BASE_URL + route)
            if payload is None
            else await client.post(BASE_URL + route, json=payload)
        )
        response.raise_for_status()
        if len(response.content) > 2_000_000:
            raise ValueError("Metadata exceeded the test's size bound")
        return response.json()


def loaded_snapshot(data):
    fields = ("name", "model", "context_length", "size", "size_vram", "expires_at")
    return [{key: row.get(key) for key in fields} for row in data.get("models", [])]


async def run_model(
    tag, context, installed, *, max_calls=MAX_CALLS, seconds=MODEL_SECONDS, reminder=False
):
    report = {
        "model": tag,
        "started_at": datetime.now(UTC).isoformat(),
        "calls": [],
        "request_shapes": [],
        "read_only_tool_executions": 0,
        "requested_context_tokens": context,
        "max_output_tokens_per_call": MAX_OUTPUT,
        "max_calls": max_calls,
        "inference_deadline_seconds": seconds,
        "prompt_variant": "stronger_tool_reminder" if reminder else "initial",
        "marker_matched": False,
        "outcome": "not_started",
    }
    if tag not in installed:
        report["outcome"] = "skipped_not_installed"
        return report

    async def observe_request(request):
        if request.method == "POST" and request.url.path == "/api/chat":
            body = json.loads(request.content)
            report["request_shapes"].append(
                {
                    "method": request.method,
                    "path": request.url.path,
                    "model": body["model"],
                    "options": body["options"],
                    "think": body.get("think", "omitted"),
                    "message_roles": [message["role"] for message in body["messages"]],
                    "tool_names": [tool["function"]["name"] for tool in body.get("tools", [])],
                }
            )

    async with httpx.AsyncClient(
        timeout=seconds,
        follow_redirects=False,
        trust_env=False,
        event_hooks={"request": [observe_request]},
    ) as client:
        before = await metadata(client, "/api/ps")
        show = await metadata(client, "/api/show", {"model": tag})
        loaded = next((row for row in before.get("models", []) if row.get("name") == tag), {})
        limits = ollama_context_limits(show, loaded)
        report["ps_before"] = loaded_snapshot(before)
        report["reported_context_limits"] = limits
        report["capabilities"] = show.get("capabilities", [])
        report["installed_details"] = installed[tag].get("details", {})
        thinking = show.get("thinking", {})
        disable_thinking = isinstance(thinking, dict) and False in thinking.get("values", [])
        config = apply_context_limits(
            replace(
                resolve_model("ollama/" + tag),
                context_mode="manual",
                context_window=context,
                max_output_tokens=MAX_OUTPUT,
                timeout_seconds=seconds,
                reasoning_effort="none" if disable_thinking else None,
            ),
            limits,
        )
        report["effective_context_tokens"] = config.context_window
        adapter = OllamaAdapter(config, client)
        messages = [Message("user", [Text(REMINDER if reminder else PROMPT)])]
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="smok-context-local-") as directory:
                root = Path(directory)
                marker = "SMOK_MARKER_" + uuid.uuid4().hex
                marker_file = root / "marker.txt"
                marker_file.write_text(marker, encoding="utf-8")
                report["marker_sha256"] = hashlib.sha256(marker.encode()).hexdigest()
                async with asyncio.timeout(seconds):
                    for number in range(1, max_calls + 1):
                        call_started = time.monotonic()
                        counts, blocks, tool_calls = Counter(), [], []
                        call_report = {"number": number}
                        report["calls"].append(call_report)
                        async with aclosing(adapter.stream(SYSTEM, messages, [TOOL])) as events:
                            async for event in events:
                                counts[event.type] += 1
                                if event.type == "text_delta":
                                    blocks.append(Text(event.data["text"]))
                                elif event.type == "provider_state":
                                    blocks.append(ProviderState(**event.data))
                                elif event.type == "tool_call":
                                    call = ToolCall(**event.data)
                                    blocks.append(call)
                                    tool_calls.append(call)
                                elif event.type == "usage":
                                    call_report["usage"] = event.data
                                elif event.type == "stop":
                                    call_report["stop_reason"] = event.data["reason"]
                        text = "".join(block.text for block in blocks if isinstance(block, Text))
                        call_report.update(
                            duration_seconds=round(time.monotonic() - call_started, 3),
                            event_counts=dict(counts),
                            text_characters=len(text),
                            tool_call_count=len(tool_calls),
                        )
                        messages.append(Message("assistant", blocks))
                        if tool_calls:
                            results = []
                            for call in tool_calls:
                                arguments = json.loads(call.arguments)
                                if call.name != "read_file" or arguments != {"path": "marker.txt"}:
                                    report["outcome"] = "unexpected_tool_request_rejected"
                                    break
                                results.append(
                                    ToolResult(call.id, marker_file.read_text(encoding="utf-8"))
                                )
                                report["read_only_tool_executions"] += 1
                            if report["outcome"] == "unexpected_tool_request_rejected":
                                break
                            messages.append(Message("user", results))
                        else:
                            report["marker_matched"] = text.strip() == marker
                            report["outcome"] = (
                                "passed"
                                if report["marker_matched"]
                                and report["read_only_tool_executions"] > 0
                                else "incorrect_or_missing_final_answer"
                            )
                            break
                    else:
                        report["outcome"] = "call_limit_reached"
                report["marker_unchanged"] = marker_file.read_text(encoding="utf-8") == marker
                report["temporary_project_file_count"] = await asyncio.to_thread(
                    lambda: len(list(root.iterdir()))
                )
        except TimeoutError:
            report["outcome"] = "timed_out"
        except Exception as exc:
            # Adapter errors are neutral, but only persist the class here.
            report["outcome"] = "adapter_error"
            report["error_type"] = type(exc).__name__
        finally:
            report["duration_seconds"] = round(time.monotonic() - started, 3)
            after = await metadata(client, "/api/ps")
            report["ps_after"] = loaded_snapshot(after)
            matching = [row for row in after.get("models", []) if row.get("name") == tag]
            report["allocation_matches_request"] = bool(matching) and all(
                row.get("context_length") == config.context_window for row in matching
            )
    return report


async def main(*, follow_up=False):
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
        tags = await metadata(client, "/api/tags")
        version = await metadata(client, "/api/version")
    installed = {row["name"]: row for row in tags.get("models", [])}
    output = Path(__file__).with_name("local-model-validation.json")
    if follow_up:
        evidence = json.loads(output.read_text(encoding="utf-8"))
        original = next(row for row in evidence["models"] if row["model"] == "qwen2.5-coder:3b")
        if "follow_up" in original:
            raise SystemExit(
                "A follow-up is already recorded; the original budget cannot be reused."
            )
        remaining_calls = MAX_CALLS - len(original["calls"])
        remaining_seconds = MODEL_SECONDS - original["duration_seconds"]
        if remaining_calls <= 0 or remaining_seconds <= 0:
            raise SystemExit("No original Qwen test budget remains.")
        result = await run_model(
            "qwen2.5-coder:3b",
            16384,
            installed,
            max_calls=min(2, remaining_calls),
            seconds=remaining_seconds,
            reminder=True,
        )
        original["follow_up"] = result
        output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    key: result[key]
                    for key in (
                        "model",
                        "outcome",
                        "duration_seconds",
                        "allocation_matches_request",
                    )
                    if key in result
                }
            ),
            flush=True,
        )
        return
    evidence = {"tested_at": datetime.now(UTC).isoformat(), "server_version": version, "models": []}
    for tag, context in SELECTIONS:
        result = await run_model(tag, context, installed)
        evidence["models"].append(result)
        output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    key: result[key]
                    for key in (
                        "model",
                        "outcome",
                        "duration_seconds",
                        "allocation_matches_request",
                    )
                    if key in result
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--qwen-follow-up",
        action="store_true",
        help="Use only the remaining original Qwen budget with a stronger tool reminder",
    )
    args = parser.parse_args()
    asyncio.run(main(follow_up=args.qwen_follow_up))
