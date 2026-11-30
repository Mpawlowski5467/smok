"""Cleanup lists first, removes only regenerable state, and unregisters worktrees."""

import json
import os
import subprocess
import time

from smok import cleanup
from smok.state import state_path
from smok.team.worktrees import Worktrees


def age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


def test_plan_selects_only_old_regenerable_state(tmp_path):
    outputs = state_path(tmp_path, "outputs")
    sessions = state_path(tmp_path, "sessions")
    shares = state_path(tmp_path, "shares")
    for directory in (outputs, sessions, shares):
        directory.mkdir(parents=True)
    (outputs / "old.txt").write_text("x" * 100)
    (outputs / "new.txt").write_text("y")
    (sessions / "old.jsonl").write_text("{}")
    (shares / "expired.json").write_text(json.dumps({"title": "t", "expires": 1}))
    (shares / "live.json").write_text(json.dumps({"title": "t", "expires": time.time() + 99}))
    age(outputs / "old.txt", 40)
    age(sessions / "old.jsonl", 400)
    rows = cleanup.plan(tmp_path, days=30)
    assert sorted(row["path"].name for row in rows) == ["expired.json", "old.txt"]
    assert cleanup.apply(tmp_path, rows) > 0
    assert (sessions / "old.jsonl").exists() and (outputs / "new.txt").exists()
    assert not (outputs / "old.txt").exists() and (shares / "live.json").exists()


def test_old_team_runs_are_unregistered_from_the_users_repository(tmp_path):
    def run(*args):
        return subprocess.run(
            ["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True
        ).stdout

    run("init", "-q")
    (tmp_path / "a.txt").write_text("a\n")
    run("add", "a.txt")
    run("-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "init")
    worktrees = Worktrees(tmp_path)
    worktrees.create("worker-1", "HEAD")
    assert "worker-1" in run("worktree", "list")
    age(worktrees.directory, 40)
    rows = cleanup.plan(tmp_path, days=30)
    assert [row["kind"] for row in rows] == ["team run"]
    cleanup.apply(tmp_path, rows)
    assert not worktrees.directory.exists()
    assert "worker-1" not in run("worktree", "list")


def test_cli_lists_without_removing_unless_confirmed(tmp_path, monkeypatch, capsys):
    from smok import cli

    outputs = state_path(tmp_path, "outputs")
    outputs.mkdir(parents=True)
    (outputs / "old.txt").write_text("x")
    age(outputs / "old.txt", 40)
    monkeypatch.setattr("sys.argv", ["smok", "-C", str(tmp_path), "--cleanup"])
    assert cli.main() == 0
    assert "Nothing was removed" in capsys.readouterr().out and (outputs / "old.txt").exists()
    monkeypatch.setattr("sys.argv", ["smok", "-C", str(tmp_path), "--cleanup-apply"])
    assert cli.main() == 0
    assert not (outputs / "old.txt").exists()
