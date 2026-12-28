from dataclasses import replace

import pytest
from test_loop import DONE
from test_phase3_context import SUMMARIZED
from test_phase3_sessions import configured

from smok.context import groups
from smok.loop import Agent
from smok.models.context_limits import apply_context_limits
from smok.models.profiles import resolve_model
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Message, ToolCall, ToolResult


def local_agent(tmp_path, *, maximum=262144, manual=False):
    model = configured([DONE])
    config = resolve_model("ollama/fixture")
    if manual:
        config = replace(config, context_mode="manual", context_window=4096, max_output_tokens=1024)
    model.config = apply_context_limits(
        config,
        {
            "model_max_tokens": maximum,
            "runtime_context_tokens": 4096,
            "runtime_source": "Ollama /api/ps",
        },
    )
    return Agent(model, ToolRegistry(Workspace(tmp_path)), self_check=False)


async def test_small_loaded_local_window_grows_for_tools_before_request(tmp_path):
    agent = local_agent(tmp_path)
    events = [event async for event in agent.run("Read the task, then explain the next step.")]
    assert events[-1].data["reason"] == "complete"
    assert 4096 < agent.config.context_window <= 32768
    assert agent.config.context_limits["runtime_context_tokens"] == 4096
    assert agent.config.context_limits["requested_context_tokens"] == agent.config.context_window
    assert agent.usage.requests == 1


def test_local_context_growth_restores_output_preference_and_includes_it_in_sizing(tmp_path):
    agent = local_agent(tmp_path)
    assert agent.config.max_output_tokens == 1024
    assert agent.config.context_limits["configured_output_tokens"] == 4096
    # 5k input + old 1k reserve would stop at 8k. Restoring the intended
    # 4k allowance needs 16k to remain below the compaction threshold.
    assert agent.fit_local_context({"input_tokens": 5000})
    assert agent.config.context_window == 16384
    assert agent.config.max_output_tokens == 4096
    assert agent.config.context_limits["output_reserve_tokens"] == 4096
    assert agent.config.context_limits["runtime_context_tokens"] == 4096
    assert agent.config.context_limits["requested_context_tokens"] == 16384
    assert not any(
        "Output allowance was reduced" in note for note in agent.config.context_limits["notes"]
    )


def test_local_growth_preserves_reported_output_maximum_and_its_source(tmp_path):
    agent = local_agent(tmp_path)
    metadata = {
        **agent.config.context_limits,
        "max_output_tokens": 2048,
        "output_source": "Reported runtime output maximum",
    }
    agent.model.config = apply_context_limits(agent.config, metadata)
    assert agent.fit_local_context({"input_tokens": 20000})
    assert agent.config.context_window == 32768
    assert agent.config.max_output_tokens == 2048
    assert agent.config.context_limits["output_reserve_tokens"] == 2048
    assert agent.config.context_limits["max_output_tokens"] == 2048
    assert agent.config.context_limits["output_source"] == "Reported runtime output maximum"
    assert agent.config.context_limits["configured_output_tokens"] == 4096


def test_local_growth_keeps_request_room_when_output_preference_exceeds_ceiling(tmp_path):
    agent = local_agent(tmp_path, maximum=8192)
    agent.model.config = replace(
        agent.config,
        context_limits={**agent.config.context_limits, "configured_output_tokens": 65536},
    )
    assert agent.fit_local_context({"input_tokens": 2000})
    assert agent.config.context_window == 8192
    assert (
        agent.config.max_output_tokens
        == agent.config.context_limits["output_reserve_tokens"]
        == 2048
    )
    assert agent.config.context_limits["configured_output_tokens"] == 65536
    assert agent.config.context_limits["model_max_tokens"] == 8192
    assert any(
        "Output allowance was reduced" in note for note in agent.config.context_limits["notes"]
    )


@pytest.mark.parametrize("manual,maximum", [(True, 262144), (False, 4096)])
def test_auto_growth_never_overrides_manual_or_reported_model_max(tmp_path, manual, maximum):
    agent = local_agent(tmp_path, maximum=maximum, manual=manual)
    assert not agent.fit_local_context({"input_tokens": 20000})
    assert agent.config.context_window == 4096


def test_unknown_local_capacity_never_auto_allocates_giant_history(tmp_path):
    agent = local_agent(tmp_path)
    assert agent.fit_local_context({"input_tokens": 500000})
    assert agent.config.context_window == 32768


async def test_switch_to_smaller_window_compacts_recent_complete_exchanges(tmp_path):
    model = configured([SUMMARIZED, DONE], max_output_tokens=512, keep_recent=4)
    agent = Agent(model, ToolRegistry(Workspace(tmp_path)), self_check=False)
    fixed = agent.context_report()["input_tokens"]
    model.config = replace(model.config, context_window=fixed + 7000, context_mode="manual")
    agent.messages = [
        block
        for index in range(3)
        for block in (
            Message("assistant", [ToolCall(str(index), "read_file", '{"path":"file.txt"}')]),
            Message("user", [ToolResult(str(index), "evidence " * 1200)]),
        )
    ]
    events = [event async for event in agent.run("Continue and preserve the public API")]
    assert any(event.type == "compaction_finished" for event in events)
    assert events[-1].data["reason"] == "complete"
    assert agent.usage.requests == 2
    assert groups(agent.messages)  # No orphaned call/result boundaries after shrinking.
    assert any(
        "preserve the public API" in getattr(block, "text", "")
        for message in model.histories[-1]
        for block in message.content
    )
