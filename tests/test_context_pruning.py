"""Stale tool output is cleared before any summary call is spent."""

import json

from test_loop import DONE, STOP, ScriptedModel, call

from smok.context import Context
from smok.loop import Agent
from smok.models.profiles import ModelConfig
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Message, Text, ToolCall, ToolResult


def exchange(index, size, name="grep", arguments="{}"):
    return [
        Message("assistant", [ToolCall(f"c{index}", name, arguments)]),
        Message("user", [ToolResult(f"c{index}", f"result {index} " + "x" * size)]),
    ]


def test_prune_clears_only_large_old_outputs_and_keeps_them_retrievable():
    saved = []

    def archive(text):
        saved.append(text)
        return "a" * 32, False

    messages = [Message("user", [Text("Find the bug")])]
    messages += exchange(1, 5000, "read_file", json.dumps({"path": "a.py"}))
    messages += exchange(2, 40) + exchange(3, 5000) + exchange(4, 5000)
    pruned, cleared, reads = Context.prune(messages, 2, archive)
    assert cleared == 1 and reads == ["a.py"] and len(saved) == 1
    old = pruned[2].content[0]
    assert old.tool_call_id == "c1" and len(old.content) < 700
    assert old.content.startswith("result 1") and 'read_output id="' + "a" * 32 in old.content
    # Small and recent results, and the request itself, are untouched.
    assert pruned[0] == messages[0] and pruned[4:] == messages[4:]
    # Idempotent: nothing further to clear, so compaction is the next step.
    assert Context.prune(pruned, 2, archive)[1] == 0
    # An existing archive pointer is reused rather than stored twice.
    tail = '\n[Preview truncated. Full tool output saved: beef. Use read_output with id="beef"]'
    again = [messages[0], *exchange(1, 5000), *exchange(2, 5), *exchange(3, 5)]
    again[2] = Message("user", [ToolResult("c1", "y" * 4000 + tail)])
    result, cleared, _ = Context.prune(again, 2, archive)
    assert cleared == 1 and len(saved) == 1 and 'id="beef"' in result[2].content[0].content


def test_a_result_that_quotes_the_note_is_cleared_only_once():
    quoted = "x" * 3000 + "\n[Preview truncated. This is part of the file.]\n" + "y" * 3000
    messages = exchange(1, 0) + exchange(2, 5) + exchange(3, 5)
    messages[1] = Message("user", [ToolResult("c1", quoted)])
    pruned, cleared, _ = Context.prune(messages, 2, lambda _text: ("a" * 32, False))
    assert cleared == 1 and len(pruned[1].content[0].content) < 700
    assert Context.prune(pruned, 2, lambda _text: ("b" * 32, False))[1] == 0


async def test_loop_prunes_instead_of_spending_a_summary_call(tmp_path):
    (tmp_path / "big.txt").write_text("line of text\n" * 900)
    turns = [[call("read_file", {"path": "big.txt"}, f"r{i}"), STOP] for i in range(4)]
    turns += [[call("list_dir", {}, f"l{i}"), STOP] for i in range(4)]
    model = ScriptedModel([*turns, DONE])
    model.name = "local/small"
    model.config = ModelConfig(
        "local/small",
        "small",
        "openai_compat",
        "http://localhost",
        "TEST_KEY",
        local=True,
        repo_map_tokens=0,
        max_output_tokens=512,
        context_window=12000,
        keep_recent=2,
    )
    agent = Agent(model, ToolRegistry(Workspace(tmp_path)), self_check=False, max_iterations=12)
    # Each read must return real content for the test to grow the context.
    agent.tools.workspace.read_views.clear()
    events = []
    async for event in agent.run("Inspect the file"):
        if event.type == "tool_result":
            agent.tools.workspace.read_views.clear()
        events.append(event)
    kinds = [e.type for e in events]
    assert "context_pruned" in kinds and "compaction_started" not in kinds
    pruned = next(e for e in events if e.type == "context_pruned").data
    assert pruned["after_estimated_tokens"] < pruned["before_estimated_tokens"]
    assert events[-1].data["reason"] == "complete"
    # No request was spent on summarizing: one model call per scripted response.
    assert agent.turn_requests == len(turns) + 1
