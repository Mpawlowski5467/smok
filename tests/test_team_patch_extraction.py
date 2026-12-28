"""A patch that is not UTF-8, or cannot be captured, never costs a worker its result."""

import asyncio
import json
import shlex
import sys
from pathlib import Path

import pytest
from test_loop import DONE, STOP, call
from test_phase5_lab import repository
from test_phase5_team import model, setup

from smok.journal import Journal
from smok.team import worktrees as module
from smok.team.lab import accept, council, replay
from smok.team.worktrees import PATCH_LIMIT, Worktrees, git, patch_bytes, patch_text
from smok.tools.files import ToolError
from smok.types import Event

LATIN = "caf\xe9 au lait\n".encode("latin-1")
WRITE_LATIN = f"open('menu.txt', 'wb').write({LATIN!r})"
# Three MiB of distinct lines: a text diff well above the 2 MiB patch limit.
WRITE_LARGE = "open('big.txt', 'w').write(''.join(f'{i:063d}\\n' for i in range(49152)))"


def shell(code):
    return model("local/shell", [[call("run_shell", {"command": python(code)}), STOP], DONE, DONE])


def python(code):
    return shlex.join([sys.executable, "-c", code])


def candidate(root):
    baseline = repository(root)
    worktrees = Worktrees(root)
    return worktrees, worktrees.create("worker-0", baseline), baseline


def test_non_utf8_change_yields_a_patch_that_applies_byte_for_byte(tmp_path):
    (tmp_path / "menu.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    worktrees, path, baseline = candidate(tmp_path)
    (path / "menu.txt").write_bytes(LATIN)
    (path / "new.txt").write_bytes(b"\xff\xfe raw bytes\n")
    details = worktrees.patch(path, baseline, details=True)
    patch = details.pop("patch")
    assert details["complete"] and "patch_error" not in details
    assert sorted(details["changed_files"]) == ["menu.txt", "new.txt"]
    # The evidence event is journaled as UTF-8 JSON; the patch itself keeps the bytes.
    json.dumps(details, ensure_ascii=False).encode("utf-8")
    assert "�" in details["diff"] and LATIN.strip() in patch_bytes(patch)
    assert patch_text(patch).encode("utf-8") and worktrees.patch(path, baseline) == patch
    saved = worktrees.save_patch("worker-0.patch", patch)
    assert saved.read_bytes() == patch_bytes(patch)
    git(tmp_path, "apply", "--check", "--binary", str(saved))
    git(tmp_path, "apply", "--binary", str(saved))
    assert (tmp_path / "menu.txt").read_bytes() == LATIN
    assert (tmp_path / "new.txt").read_bytes() == b"\xff\xfe raw bytes\n"


def test_oversized_or_failed_capture_is_reported_not_raised(tmp_path, monkeypatch):
    worktrees, path, baseline = candidate(tmp_path)
    (path / "big.txt").write_text("".join(f"{i:063d}\n" for i in range(49152)))
    details = worktrees.patch(path, baseline, details=True)
    assert details["patch"] is None and not details["complete"]
    assert str(PATCH_LIMIT) in details["patch_error"] and str(path) in details["patch_error"]
    # What changed is still shown, truncated, so the limitation is reviewable.
    assert details["changed_files"] == ["big.txt"] and details["diff_truncated"]
    assert 0 < len(details["diff"]) <= 100_000
    # Callers that must apply or transport the patch keep the hard limit.
    with pytest.raises(ToolError, match="capture limit"):
        worktrees.patch(path, baseline)

    def refuse(root):
        raise ToolError("Team snapshot exceeds 50 MiB or 20,000 files.")

    monkeypatch.setattr(module, "snapshot", refuse)
    details = worktrees.patch(path, baseline, details=True)
    assert details["patch"] is None and details["changed_files"] == []
    assert "exceeds 50 MiB" in details["patch_error"]
    with pytest.raises(ToolError, match="exceeds 50 MiB"):
        worktrees.patch(path, baseline)


async def test_delegated_worker_keeps_its_summary_when_the_patch_is_not_utf8(tmp_path):
    repository(tmp_path)
    events = []
    agent, team = setup(tmp_path, full_auto=True, factory=lambda c: shell(WRITE_LATIN))
    team.emit = events.append
    report = json.loads(
        await team.execute("delegate", {"tasks": [{"role": "edit", "task": "Add the menu"}]})
    )
    worker = report["workers"][0]
    assert worker["reason"] == "complete" and worker["summary"] == "Done."
    assert not worker["errors"] and "patch_error" not in worker
    patch = Path(worker["patch"])
    assert LATIN.strip() in await asyncio.to_thread(patch.read_bytes)
    git(tmp_path, "apply", "--binary", str(patch))
    assert (tmp_path / "menu.txt").read_bytes() == LATIN
    evidence = [e.data for e in events if e.type == "worker_evidence" and "diff" in e.data]
    assert evidence[0]["complete"] and evidence[0]["changed_files"] == ["menu.txt"]
    await agent.tools.close()


async def test_delegated_worker_keeps_its_summary_when_the_patch_is_too_large(tmp_path):
    repository(tmp_path)
    events = []
    agent, team = setup(tmp_path, full_auto=True, factory=lambda c: shell(WRITE_LARGE))
    team.emit = events.append
    report = json.loads(
        await team.execute("delegate", {"tasks": [{"role": "edit", "task": "Generate data"}]})
    )
    worker = report["workers"][0]
    # Before: reason "error", an empty summary, and only a generic capture-limit message.
    assert worker["reason"] == "complete" and worker["summary"] == "Done."
    assert not worker["errors"] and "patch" not in worker
    assert "no patch file was saved" in worker["patch_error"]
    assert worker["workspace"] in worker["patch_error"]
    assert (Path(worker["workspace"]) / "big.txt").stat().st_size == 3 * 1024 * 1024
    evidence = [e.data for e in events if e.type == "worker_evidence" and "diff" in e.data]
    assert not evidence[0]["complete"] and evidence[0]["changed_files"] == ["big.txt"]
    # The retained report on disk carries the same explanation.
    saved = json.loads(await asyncio.to_thread(Path(report["report"]).read_text))
    assert saved["workers"][0]["patch_error"] == worker["patch_error"]
    await agent.tools.close()


async def test_council_accepts_a_non_utf8_candidate_and_skips_one_without_a_patch(tmp_path):
    repository(tmp_path)
    agent, team = setup(
        tmp_path,
        full_auto=True,
        factory=lambda c: shell(WRITE_LARGE if c.name == "local/large" else WRITE_LATIN),
    )
    check = python("import os; assert os.path.exists('menu.txt') or os.path.exists('big.txt')")
    events = [
        e async for e in council(team, "Add data", ["local/large", "local/latin"], check=check)
    ]
    report = next(e.data for e in events if e.type == "council_finished")
    large, latin = report["candidates"]
    # The first candidate passed its check but has no patch, so it is kept and not selected.
    assert large["reason"] == "complete" and large["summary"] == "Done." and large["check"]["ok"]
    assert "patch" not in large and "no patch file was saved" in large["patch_error"]
    saved = await asyncio.to_thread(Path(latin["patch"]).read_bytes)
    assert report["selected"] == 1 and LATIN.strip() in saved
    with pytest.raises(ToolError, match="capture limit"):
        await accept(team, report["id"], 0)
    assert not (tmp_path / "big.txt").exists()
    accepted = await accept(team, report["id"], 1)
    assert accepted.type == "candidate_accepted"
    assert (tmp_path / "menu.txt").read_bytes() == LATIN
    json.dumps(agent.tools.diffs, ensure_ascii=False).encode("utf-8")
    await agent.tools.close()


async def test_judge_evidence_reads_a_non_utf8_patch(tmp_path):
    repository(tmp_path)

    def factory(c):
        if c.name != "local/judge":
            return shell(WRITE_LATIN)
        answer = [
            Event("text_delta", {"text": '{"candidate":1}'}),
            Event("stop", {"reason": "stop"}),
        ]
        return model(c.name, [answer])

    agent, team = setup(tmp_path, full_auto=True, factory=factory)
    report = [
        e.data
        async for e in council(team, "Add data", ["local/a", "local/b"], judge="local/judge")
        if e.type == "council_finished"
    ][0]
    assert report["selected"] == 1 and report["selection_basis"] == "judge"
    await agent.tools.close()


async def test_replay_keeps_its_result_when_the_patch_is_too_large(tmp_path):
    baseline = repository(tmp_path)
    journal = Journal(tmp_path)
    journal.write(Event("replay_snapshot", {"commit": baseline}))
    journal.write(Event("task_started", {"prompt": "Generate data", "mode": "build"}))
    journal.close()
    agent, team = setup(tmp_path, full_auto=True, factory=lambda c: shell(WRITE_LARGE))
    events = [e async for e in replay(team, journal.id)]
    report = next(e.data for e in events if e.type == "replay_finished")
    assert report["result"]["reason"] == "complete" and report["result"]["summary"] == "Done."
    assert report["patch"] is None and "no patch file was saved" in report["patch_error"]
    assert events[-1].data["reason"] == "complete"
    await agent.tools.close()
