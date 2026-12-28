"""Measure what a todo update costs a local model under the old and new prompt layouts.

Old layout: the repository outline and todos sat in the system prompt, so a todo update
changed the first tokens of the request. New layout: they follow the conversation.

This sends real requests to a local Ollama server (no hosted provider, no cost) using
Smok's actual system prompt, tool schemas, and message serialization. It reports the
server's own counters; it does not judge answer quality.

    uv run python scripts/measure_prefix_cache.py --model gemma4:26b
"""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

import httpx

from smok.context import with_runtime_hint
from smok.loop import Agent
from smok.models.ollama import chat_url, serialize_messages
from smok.models.profiles import resolve_model
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Message, RuntimeHint, Text, ToolCall, ToolResult


class Unused:
    name = "unused"

    async def stream(self, system, messages, tools):
        raise RuntimeError("The probe sends requests itself.")
        yield


def conversation(history_chars):
    source = "\n".join(
        f"def handler_{index}(request):\n    return validate(request, rule={index})\n"
        for index in range(history_chars // 60)
    )
    return [
        Message("user", [Text("Find why validation rejects empty requests and fix it.")]),
        Message("assistant", [ToolCall("call_1", "read_file", '{"path": "service/handlers.py"}')]),
        Message("user", [ToolResult("call_1", source[:history_chars])]),
        Message(
            "assistant", [Text("The handlers delegate to validate(); I will inspect it next.")]
        ),
        Message("user", [Text("Go ahead.")]),
    ]


def todos(step, nonce=""):
    # The nonce makes each repeat a request the server has never cached.
    return [
        {"id": "1", "text": f"Read the handlers {nonce}".strip(), "status": "done"},
        {"id": "2", "text": "Inspect validate()", "status": "done" if step else "in_progress"},
        {
            "id": "3",
            "text": "Fix empty-request handling",
            "status": "in_progress" if step else "pending",
        },
    ]


def request(client, config, tools, system, messages, context_window):
    payload = {
        "model": config.model,
        "messages": serialize_messages(system, messages, config=config),
        "stream": False,
        "think": False,
        "options": {"num_ctx": context_window, "num_predict": 8, "temperature": 0},
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ],
    }
    started = time.monotonic()
    response = client.post(chat_url(config.base_url), json=payload)
    if response.status_code == 400:  # models without a thinking switch reject the field
        payload.pop("think")
        response = client.post(chat_url(config.base_url), json=payload)
    response.raise_for_status()
    data = response.json()
    return {
        "prompt_tokens": data.get("prompt_eval_count"),
        "prompt_seconds": round(data.get("prompt_eval_duration", 0) / 1e9, 3),
        "wall_seconds": round(time.monotonic() - started, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True, help="Installed Ollama model tag")
    parser.add_argument("--context", type=int, default=16384)
    parser.add_argument("--history-chars", type=int, default=18000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    config = resolve_model("ollama/" + args.model)
    with tempfile.TemporaryDirectory() as folder:
        registry = ToolRegistry(Workspace(Path(folder)))
        agent = Agent(Unused(), registry)
        base, tools = agent.base_system(), list(registry.specs)
        agent.context.map_text = "\n".join(
            f"service/module_{i}.py: class Service{i}, def handle_{i}, def validate_{i}"
            for i in range(40)
        )
        hint = "\nMODEL CALL BUDGET: 9 calls remain, including this reply and compaction.\n"
        messages = conversation(args.history_chars)

        def old_layout(step, nonce):
            outline = agent.context.map_text
            listing = "Session todos:\n" + json.dumps(todos(step, nonce))
            system = base + "\n\nRuntime context:\n" + outline + "\n" + listing
            return system, [
                *messages[:-1],
                Message("user", [*messages[-1].content, RuntimeHint(hint)]),
            ]

        def new_layout(step, nonce):
            volatile = agent.context.volatile(todos(step, nonce))
            return agent.context.system(base), with_runtime_hint(messages, hint, volatile)

        results = {"old": [], "new": []}
        with httpx.Client(timeout=600, trust_env=False) as client:
            for repeat in range(args.repeats):
                nonce = f"run {time.time_ns()}-{repeat}"
                for name, layout in (("old", old_layout), ("new", new_layout)):
                    # Fill the server's cache with this layout, then change only the todos.
                    request(client, config, tools, *layout(0, nonce), args.context)
                    results[name].append(
                        request(client, config, tools, *layout(1, nonce), args.context)
                    )

    def middle(name, key):
        values = [row[key] for row in results[name] if row[key] is not None]
        return statistics.median(values) if values else None

    summary = {
        "model": args.model,
        "context_window": args.context,
        "repeats": args.repeats,
        "measured": "the request immediately after a todo update, cache already warm",
        "old_layout": {
            key: middle("old", key) for key in ("prompt_tokens", "prompt_seconds", "wall_seconds")
        },
        "new_layout": {
            key: middle("new", key) for key in ("prompt_tokens", "prompt_seconds", "wall_seconds")
        },
        "runs": results,
    }
    text = json.dumps(summary, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n")


if __name__ == "__main__":
    main()
