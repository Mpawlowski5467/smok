"""Repeated reads cost a line, not the file, while the earlier result is still in context."""

import pytest

from smok.connections.transport import native_environment
from smok.tools.files import ToolError, Workspace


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


def test_a_repeated_request_after_the_note_returns_the_text(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    workspace = Workspace(tmp_path)
    assert "1 | one" in workspace.read_file("a.py")
    note = workspace.read_file("a.py")
    assert "unchanged" in note and "one" not in note
    # Asking again means the earlier result was not enough: the note never repeats.
    assert "1 | one" in workspace.read_file("a.py")
    assert "unchanged" in workspace.read_file("a.py")
    assert "1 | one" in workspace.read_file("a.py")
    # The note is counted per range.
    assert "2 | two" in workspace.read_file("a.py", offset=2, limit=1)
    assert "unchanged" in workspace.read_file("a.py", offset=2, limit=1)
    assert "unchanged" in workspace.read_file("a.py")


def test_a_failed_edit_makes_the_next_read_return_the_text(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\ntwo\n")
    workspace = Workspace(tmp_path)
    workspace.read_file("a.py")
    for inexact in ("three", "two"):  # no match, then more than one
        with pytest.raises(ToolError, match="match exactly once"):
            workspace.prepare_edit("a.py", inexact, "2")
        assert "1 | one" in workspace.read_file("a.py")
    # The file is unchanged and was just shown again, so a further repeat gets the note,
    # and the read still counts for the edit that follows.
    assert "unchanged" in workspace.read_file("a.py")
    assert workspace.prepare_edit("a.py", "one", "1").content == "1\ntwo\ntwo\n"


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
