"""Repeated reads cost a line, not the file, while the earlier result is still in context."""

import json

import pytest
from test_loop import STOP, call

from smok.connections.transport import native_environment
from smok.loop import Agent
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Event, ToolCall, ToolResult


def test_unchanged_reread_returns_a_stub_until_content_or_context_changes(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    workspace = Workspace(tmp_path)
    first = workspace.read_file("a.py")
    assert "1 | one" in first
    again = workspace.read_file("a.py")
    assert "unchanged" in again and "one" not in again
    # A different range has not been shown yet.
    assert "2 | two" in workspace.read_file("a.py", offset=2, limit=1)
    # Changed bytes are always shown.
    (tmp_path / "a.py").write_text("one\ntwo\nchanged\n")
    assert "3 | changed" in workspace.read_file("a.py")
    # Compaction, drops, and undo clear read records; the earlier result may be gone.
    workspace.read_hashes.clear()
    assert "1 | one" in workspace.read_file("a.py")


def test_a_read_that_stops_early_says_where_to_continue(tmp_path):
    (tmp_path / "a.py").write_text("".join(f"line {number}\n" for number in range(1, 8)))
    workspace = Workspace(tmp_path)
    first = workspace.read_file("a.py", limit=3)
    assert first.splitlines()[0] == "a.py: 7 lines; showing 1-3"
    assert first.splitlines()[-1] == (
        "[Lines 4-7 are not shown. Continue with read_file offset=4.]"
    )
    # The note for a repeated range points at the rest of the file too.
    again = workspace.read_file("a.py", limit=3)
    assert "unchanged" in again and again.endswith("Continue with read_file offset=4.")
    # A read that reaches the end of the file adds nothing.
    last = workspace.read_file("a.py", offset=4, limit=10)
    assert last.splitlines()[-1] == "7 | line 7"
    assert workspace.read_file("a.py", offset=4, limit=10).endswith("use it.")


def test_offset_zero_reads_from_the_first_line(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    workspace = Workspace(tmp_path)
    assert workspace.read_file("a.py", offset=0).splitlines()[:2] == [
        "a.py: 2 lines; showing 1-2",
        "1 | one",
    ]
    # Offsets 0 and 1 are the same range.
    assert "unchanged" in workspace.read_file("a.py", offset=1)


def test_a_read_past_the_end_says_so_and_is_not_a_read(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    workspace = Workspace(tmp_path)
    answer = workspace.read_file("a.py", offset=900, limit=100)
    assert answer == (
        "a.py: 3 lines; offset 900 is past the end, so no lines are shown. "
        "Use an offset from 1 to 3."
    )
    # Nothing was shown: asking again explains again, and the file is still unread.
    assert workspace.read_file("a.py", offset=900, limit=100) == answer
    with pytest.raises(ToolError, match="Read the file"):
        workspace.prepare_write("a.py", "one\n")
    # The last line is in range, and a real read is not undone by a later miss.
    assert workspace.read_file("a.py", offset=3).splitlines() == [
        "a.py: 3 lines; showing 3-3",
        "3 | three",
    ]
    assert workspace.read_file("a.py", offset=4) == answer.replace("900", "4")
    assert workspace.prepare_write("a.py", "one\n").content == "one\n"
    # An empty file has no line to be past, and reading it still counts.
    (tmp_path / "empty.py").write_text("")
    assert workspace.read_file("empty.py").startswith("empty.py: 0 lines")
    assert workspace.prepare_write("empty.py", "one\n").content == "one\n"


def test_stub_still_satisfies_read_before_edit(tmp_path):
    (tmp_path / "a.py").write_text("one\n")
    workspace = Workspace(tmp_path)
    workspace.read_file("a.py")
    workspace.read_file("a.py")
    pending = workspace.prepare_write("a.py", "two\n")
    assert pending.content == "two\n"


def test_native_cli_receives_only_its_own_billing_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-value")
    assert "OPENAI_API_KEY" not in native_environment() | native_environment(False, "openai")
    openai = native_environment(True, "openai")
    assert openai["OPENAI_API_KEY"] == "openai-value" and "ANTHROPIC_API_KEY" not in openai
    anthropic = native_environment(True, "anthropic")
    assert anthropic["ANTHROPIC_API_KEY"] == "anthropic-value"
    assert "OPENAI_API_KEY" not in anthropic


def test_checkpoint_blobs_are_written_without_a_process_per_file(tmp_path, monkeypatch):
    import subprocess

    from smok.checkpoints import Checkpoints

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for index in range(40):
        (tmp_path / f"f{index}.txt").write_text(f"content {index}\n")
    checkpoints = Checkpoints(tmp_path)
    calls = []
    original = checkpoints._command
    monkeypatch.setattr(
        checkpoints, "_command", lambda argv, *a, **k: calls.append(argv) or original(argv, *a, **k)
    )
    checkpoints.begin()
    (tmp_path / "f0.txt").write_text("changed\n")
    record = checkpoints.finish()
    assert not any("hash-object" in argv for argv in calls)
    assert len(calls) < 20
    # Git itself can read what was stored, and undo restores the exact bytes.
    assert record["changes"] == ["f0.txt"]
    checkpoints.undo()
    assert (tmp_path / "f0.txt").read_text() == "content 0\n"


async def test_turn_runs_without_ripgrep_and_says_so_once(tmp_path, monkeypatch):
    from dataclasses import replace

    from test_loop import DONE, agent

    from smok.tools.files import ToolError

    model_agent = agent(tmp_path, [DONE, DONE])
    model_agent.model.config = replace(model_agent.config, repo_map_tokens=500)

    async def missing(*_args, **_kwargs):
        raise ToolError("Repository maps require ripgrep on PATH.")

    monkeypatch.setattr(model_agent.tools.repo_map, "build", missing)
    first = [e async for e in model_agent.run("Say hello")]
    notices = [e for e in first if e.type == "repo_map_unavailable"]
    assert len(notices) == 1 and "ripgrep" in notices[0].data["message"]
    assert first[-1].data["reason"] == "complete" and not any(e.type == "error" for e in first)
    second = [e async for e in model_agent.run("And again")]
    assert not any(e.type == "repo_map_unavailable" for e in second)
    assert second[-1].data["reason"] == "complete"


async def test_the_read_tool_accepts_offset_zero_and_rejects_negative_offsets(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    tools = ToolRegistry(Workspace(tmp_path))
    try:
        call = ToolCall("first", "read_file", json.dumps({"path": "a.py", "offset": 0}))
        assert "1 | one" in await tools.execute(tools.prepare(call), approved=True)
        with pytest.raises(ToolError, match="Invalid arguments"):
            tools.prepare(ToolCall("bad", "read_file", json.dumps({"path": "a.py", "offset": -1})))
    finally:
        await tools.close()


def test_the_unchanged_note_is_given_once_then_the_text_is_shown_again(tmp_path):
    """A model that asks again after the note needs the text, not the same note."""
    (tmp_path / "a.py").write_text("one\ntwo\nthree\n")
    workspace = Workspace(tmp_path)
    first = workspace.read_file("a.py")
    assert "unchanged" in workspace.read_file("a.py")
    assert workspace.read_file("a.py") == first
    # The text is recent again, so the next repeat costs a line once more.
    assert "unchanged" in workspace.read_file("a.py")
    # Each range has its own note, and the file stays read throughout.
    workspace.read_file("a.py", offset=2, limit=1)
    assert workspace.read_file("a.py") == first
    assert "unchanged" in workspace.read_file("a.py", offset=2, limit=1)
    assert workspace.prepare_write("a.py", "one\n").path == "a.py"


class InsistentModel:
    """Asks for the file until its text arrives, as gemma4:26b does in a follow-up."""

    name = "fixture/insistent"

    async def stream(self, system, messages, tools):
        last = messages[-1].content[0]
        if isinstance(last, ToolResult) and "1 | one" in last.content:
            yield Event("text_delta", {"text": "Seen."})
            yield Event("stop", {"reason": "stop"})
        else:
            yield call("read_file", {"path": "a.py"}, f"c{len(messages)}")
            yield STOP


async def test_a_follow_up_that_needs_a_file_read_before_is_not_stuck(tmp_path):
    (tmp_path / "a.py").write_text("one\n")
    agent = Agent(InsistentModel(), ToolRegistry(Workspace(tmp_path)), max_iterations=4)
    for prompt in ("Read a.py", "Now use it again", "And once more"):
        events = [event async for event in agent.run(prompt)]
        assert events[-1].data["reason"] == "complete", prompt
