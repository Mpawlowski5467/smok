"""Checkpoints stay usable on large workspaces and over long sessions."""

import json
import os
import subprocess
import time

from test_loop import DONE, STOP, agent, call

from smok import checkpoints as module
from smok.checkpoints import Checkpoints
from smok.state import state_path


def repository(root, files):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return Checkpoints(root)


def age(root, seconds=10):
    stamp = time.time() - seconds
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.parts and ".smok" not in path.parts:
            os.utime(path, (stamp, stamp))


def turn(checkpoints, change):
    checkpoints.begin()
    change()
    return checkpoints.finish()


def test_history_stays_small_and_a_new_process_can_still_undo(tmp_path):
    checkpoints = repository(tmp_path, {f"f{i}.txt": f"{i}\n" for i in range(60)})
    for step in range(5):
        turn(checkpoints, lambda step=step: (tmp_path / "f0.txt").write_text(f"step {step}\n"))
    history = state_path(tmp_path, "checkpoints", "history.json")
    saved = json.loads(history.read_text())
    assert saved["version"] == 2 and '"entries":' not in history.read_text()
    # Consecutive boundaries share one stored map: before N is after N-1.
    maps = list(state_path(tmp_path, "checkpoints", "maps").iterdir())
    assert len(maps) == 6
    assert history.stat().st_size < 4000
    fresh = Checkpoints(tmp_path)
    assert [row["id"] for row in fresh.list()] == [1, 2, 3, 4, 5]
    assert all(isinstance(r["after"], module.Snapshot) for r in fresh.history)
    fresh.undo()
    assert (tmp_path / "f0.txt").read_text() == "step 3\n"


def test_history_written_by_the_previous_format_still_restores(tmp_path):
    checkpoints = repository(tmp_path, {"a.txt": "old\n"})
    turn(checkpoints, lambda: (tmp_path / "a.txt").write_text("new\n"))
    inline = {
        "version": 1,
        "pending": None,
        "history": [
            {
                **record,
                "before": {
                    "commit": record["before"]["commit"],
                    "entries": record["before"]["entries"],
                },
                "after": {
                    "commit": record["after"]["commit"],
                    "entries": record["after"]["entries"],
                },
            }
            for record in checkpoints.history
        ],
    }
    state_path(tmp_path, "checkpoints", "history.json").write_text(json.dumps(inline))
    Checkpoints(tmp_path).undo()
    assert (tmp_path / "a.txt").read_text() == "old\n"


def test_oversized_file_no_longer_fails_the_turn_and_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "MAX_FILE", 64)
    checkpoints = repository(tmp_path, {"small.txt": "old\n", "big.bin": "x" * 500})

    def change():
        (tmp_path / "small.txt").write_text("new\n")
        (tmp_path / "big.bin").write_text("y" * 700)

    record = turn(checkpoints, change)
    assert record["changes"] == ["big.bin", "small.txt"]
    assert record["unrestorable"] == ["big.bin"]
    undone = checkpoints.undo()
    assert undone["unrestorable"] == ["big.bin"]
    assert (tmp_path / "small.txt").read_text() == "old\n"
    # The large file is left exactly as it is: never deleted, never guessed at.
    assert (tmp_path / "big.bin").read_text() == "y" * 700


def test_workspace_over_the_limit_runs_without_a_checkpoint(tmp_path, monkeypatch):
    checkpoints = repository(tmp_path, {f"f{i}.txt": "x\n" for i in range(6)})
    monkeypatch.setattr(module, "MAX_FILES", 4)
    assert checkpoints.begin() is None
    assert "more than 4 files" in checkpoints.unavailable and checkpoints.lock is not None
    assert checkpoints.finish() is None and checkpoints.lock is None
    assert checkpoints.list() == []


async def test_turn_completes_when_the_workspace_is_too_large_to_snapshot(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for index in range(6):
        (tmp_path / f"f{index}.txt").write_text("x\n")
    monkeypatch.setattr(module, "MAX_FILES", 4)

    async def allow(_prepared):
        return True

    model_agent = agent(
        tmp_path,
        [
            [call("read_file", {"path": "f0.txt"}), STOP],
            [call("write_file", {"path": "f0.txt", "content": "changed\n"}), STOP],
            DONE,
        ],
        approver=allow,
        checkpoints=Checkpoints(tmp_path),
    )
    events = [e async for e in model_agent.run("Change it")]
    kinds = [e.type for e in events]
    assert "checkpoint_unavailable" in kinds and "error" not in kinds
    assert "checkpoint_created" not in kinds and "checkpoint_finished" not in kinds
    assert events[-1].data["reason"] == "complete"
    assert (tmp_path / "f0.txt").read_text() == "changed\n"
    assert model_agent.checkpoints.lock is None


async def test_edits_to_ignored_files_are_undone(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(".env\nlocal/\n")
    (tmp_path / ".env").write_text("TOKEN=original\n")
    (tmp_path / "app.py").write_text("print('hi')\n")

    async def allow(_prepared):
        return True

    model_agent = agent(
        tmp_path,
        [
            [call("read_file", {"path": ".env"}), STOP],
            [
                call("write_file", {"path": ".env", "content": "TOKEN=changed\n"}, "w1"),
                call("write_file", {"path": "local/cache.txt", "content": "new\n"}, "w2"),
                STOP,
            ],
            DONE,
        ],
        approver=allow,
        checkpoints=Checkpoints(tmp_path),
    )
    events = [e async for e in model_agent.run("Update local settings")]
    finished = next(e for e in events if e.type == "checkpoint_finished")
    assert finished.data["paths"] == [".env", "local/cache.txt"]
    assert (tmp_path / ".env").read_text() == "TOKEN=changed\n"
    await model_agent.undo()
    assert (tmp_path / ".env").read_text() == "TOKEN=original\n"
    assert not (tmp_path / "local" / "cache.txt").exists()


def test_unchanged_files_are_not_reread_and_changes_are_still_seen(tmp_path):
    checkpoints = repository(tmp_path, {f"f{i}.txt": f"{i}\n" for i in range(30)})
    age(tmp_path)
    stored = []
    original = checkpoints._store
    checkpoints._store = lambda oid, raw: stored.append(oid) or original(oid, raw)
    checkpoints.begin()
    assert len(stored) == 30
    (tmp_path / "f3.txt").write_text("edited just now\n")
    record = checkpoints.finish()
    # Only the edited file was read again for the end boundary.
    assert len(stored) == 31 and record["changes"] == ["f3.txt"]
    checkpoints.undo()
    assert (tmp_path / "f3.txt").read_text() == "3\n"


def test_compaction_keeps_every_checkpoint_restorable(tmp_path):
    checkpoints = repository(tmp_path, {f"f{i}.txt": f"{i}\n" * 50 for i in range(20)})
    turn(checkpoints, lambda: (tmp_path / "f1.txt").write_text("first\n"))
    turn(checkpoints, lambda: (tmp_path / "f2.txt").write_text("second\n"))
    checkpoints.compact()
    objects = state_path(tmp_path, "checkpoints", "objects.git") / "objects"
    assert list((objects / "pack").glob("*.pack"))
    fresh = Checkpoints(tmp_path)
    age(tmp_path)
    calls = []
    original = fresh._command
    fresh._command = lambda argv, *a, **k: calls.append(argv) or original(argv, *a, **k)
    turn(fresh, lambda: (tmp_path / "f3.txt").write_text("third\n"))
    # Packed blobs are recognised, not rewritten one process at a time.
    assert not any("hash-object" in argv for argv in calls)
    fresh.undo()
    fresh.restore_to(1)
    assert (tmp_path / "f1.txt").read_text() == "first\n"
    assert (tmp_path / "f2.txt").read_text() == "2\n" * 50
