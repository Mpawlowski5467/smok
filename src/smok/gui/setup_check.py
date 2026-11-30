"""Explicit, bounded model generation checks in a disposable workspace."""

import asyncio
import json
import tempfile
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path
from secrets import token_hex

from smok import __version__
from smok.diagnostics import item
from smok.loop import Agent
from smok.models.base import ModelError
from smok.permissions import PermissionPolicy
from smok.team.coordinator import final_text
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Event
from smok.usage import RunBudget

LIMITS = {"requests": 3, "tokens": 16_000, "output_tokens_per_request": 512, "seconds": 45}


async def generation_check(service, model=None):
    selected = service.config.resolve(model)
    config = replace(
        selected,
        max_output_tokens=min(selected.max_output_tokens, 512),
        timeout_seconds=min(selected.timeout_seconds, 30),
        repo_map_tokens=0,
        count_tokens=False,
    )
    config.api_key()
    nonce = token_hex(16)
    catalog = getattr(service, "model_catalog", None)

    def record(event):
        if catalog is not None:
            catalog.record_event(selected, event, session_id=nonce, source="setup_check")

    reason, read_ids, read_ok, failure = None, set(), False, False
    with tempfile.TemporaryDirectory(prefix="smok-setup-check-") as directory:
        root = await asyncio.to_thread(Path(directory).resolve)
        (root / "setup-check.txt").write_text(nonce + "\n")
        tools = ToolRegistry(Workspace(root), mode="plan")
        tools.allowed_tools = frozenset({"read_file"})
        tools.enable_hooks = False
        agent = Agent(
            service.factory(config),
            tools,
            policy=PermissionPolicy(tools.settings, "ask"),
            max_iterations=LIMITS["requests"],
            budget=RunBudget(tokens=LIMITS["tokens"], max_requests=LIMITS["requests"]),
            turn_timeout=LIMITS["seconds"],
            self_check=False,
        )
        try:
            async with asyncio.timeout(LIMITS["seconds"]):
                async with aclosing(
                    agent.run(
                        "This is a setup check in a disposable workspace. Call read_file on "
                        "setup-check.txt, then return the exact token from that file in your "
                        "final answer. Do not read any other path."
                    )
                ) as events:
                    async for event in events:
                        if event.type != "turn_finished":
                            record(event)
                        if event.type == "tool_call" and event.data.get("name") == "read_file":
                            try:
                                arguments = json.loads(event.data["arguments"])
                                if not isinstance(arguments, dict):
                                    continue
                                path = tools.workspace.resolve(arguments.get("path"))
                            except (ValueError, TypeError):
                                continue
                            except ToolError:
                                continue
                            if path == root / "setup-check.txt":
                                read_ids.add(event.data["id"])
                        elif event.type == "tool_result":
                            if event.data.get("id") in read_ids and not event.data.get("is_error"):
                                read_ok = True
                        elif event.type == "turn_finished":
                            reason = event.data.get("reason")
                        elif event.type in {"error", "budget_exhausted"}:
                            failure = True
        except (TimeoutError, ModelError, ToolError, OSError, ValueError):
            failure = True
        finally:
            await tools.close()
        answer = final_text(agent)
        generated = bool(answer) and reason == "complete" and not failure
        tool_ok = generated and read_ok and nonce in answer
        record(Event("turn_finished", {"reason": "complete" if tool_ok else "setup_check_failed"}))
        checks = [
            item(
                "generation",
                "Model generation",
                "ok" if generated else "error",
                "The model completed a bounded generation request."
                if generated
                else "The generation check did not complete within its limits.",
                "Check the selected model, endpoint, credentials, and output allowance."
                if not generated
                else "",
            ),
            item(
                "tool_use",
                "Tool use",
                "ok" if tool_ok else "error",
                "The model read a disposable fixture and returned its random token."
                if tool_ok
                else "The check did not observe both a successful file read and its token "
                "in the final answer.",
                "Choose a model that supports structured tool calls." if not tool_ok else "",
            ),
        ]
        return {
            "schema_version": 1,
            "smok_version": __version__,
            "workspace": str(service.root),
            "model": config.name,
            "ok": generated and tool_ok,
            "probe_requested": False,
            "generation_requested": True,
            "generation_requests": agent.usage.requests,
            "limits": {
                **LIMITS,
                **({"output_tokens_are_estimates": True} if config.adapter == "native_cli" else {}),
            },
            "usage": agent.usage.export(),
            "checks": checks,
        }
