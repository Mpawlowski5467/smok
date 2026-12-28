"""Cleanup lists first, removes only regenerable state, and unregisters worktrees."""

import json
import os
import subprocess
import time

import pytest

from smok import cleanup
from smok.state import state_path
from smok.team.worktrees import Worktrees, snapshot
from smok.tools.files import ToolError

SNAPSHOTS = "refs/smok/snapshots/"


def age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


def repository(root):
    """A user repository with one commit; returns a runner for plain git commands."""

    def run(*args, date=None):
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@localhost"}
        env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@localhost"}
        if date is not None:
            env |= {"GIT_AUTHOR_DATE": f"{date} +0000", "GIT_COMMITTER_DATE": f"{date} +0000"}
        return subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env
        ).stdout.strip()

    run("init", "-q", "--initial-branch=main")
    (root / "a.txt").write_text("a\n")
    run("add", "a.txt")
    run("commit", "-qm", "init")
    return run


def old_snapshot(run, days, message="old"):
    """A snapshot ref as team runs leave it, committed `days` ago."""
    date = int(time.time() - days * 86400)
    commit = run("commit-tree", run("rev-parse", "HEAD^{tree}"), "-m", message, date=date)
    run("update-ref", SNAPSHOTS + commit, commit)
    return commit


def snapshot_refs(run):
    return set(run("for-each-ref", "--format=%(refname)", SNAPSHOTS).split())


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


def test_snapshot_refs_older_than_the_retention_are_listed_then_removed(tmp_path):
    run = repository(tmp_path)
    head = run("rev-parse", "HEAD")
    old = old_snapshot(run, 40)
    recent, _ = snapshot(tmp_path)  # what a team run leaves behind today
    kept = old_snapshot(run, 10, "kept")
    run("update-ref", "refs/smok/other/" + old, old)  # not a snapshot ref: never touched
    rows = cleanup.plan(tmp_path, days=30)
    assert rows == [
        {"kind": "team snapshot ref", "ref": SNAPSHOTS + old, "commit": old, "bytes": 0}
    ]
    assert cleanup.describe(rows) == [
        "team snapshot ref: 1 item(s), space returns at Git's next gc"
    ]
    # Planning lists; nothing is removed until the user applies it.
    assert snapshot_refs(run) == {SNAPSHOTS + old, SNAPSHOTS + recent, SNAPSHOTS + kept}
    assert cleanup.apply(tmp_path, rows) == 0
    # Snapshots inside the retention still pin the starting revision of their runs.
    assert snapshot_refs(run) == {SNAPSHOTS + recent, SNAPSHOTS + kept}
    assert run("rev-parse", "refs/smok/other/" + old) == old
    assert run("rev-parse", "HEAD") == head and run("status", "--porcelain") == ""
    assert cleanup.plan(tmp_path, days=30) == []
    # A shorter retention reaches the ten-day-old one, and only that one.
    assert [row["commit"] for row in cleanup.plan(tmp_path, days=5)] == [kept]


def test_old_team_run_and_its_snapshot_refs_go_in_the_same_cleanup(tmp_path):
    run = repository(tmp_path)
    baseline, _ = snapshot(tmp_path)
    worktrees = Worktrees(tmp_path)
    path = worktrees.create("worker-0", baseline)
    (path / "a.txt").write_text("changed\n")
    worktrees.patch(path, baseline)  # snapshots the worker's result as a second ref
    assert len(snapshot_refs(run)) == 2
    assert cleanup.plan(tmp_path, days=30) == []
    later = time.time() + 40 * 86400
    rows = cleanup.plan(tmp_path, days=30, now=later)
    assert sorted(row["kind"] for row in rows) == ["team run"] + ["team snapshot ref"] * 2
    assert any(line.startswith("team snapshot ref: 2 item(s)") for line in cleanup.describe(rows))
    cleanup.apply(tmp_path, rows)
    assert snapshot_refs(run) == set() and not worktrees.directory.exists()
    assert "worker-0" not in run("worktree", "list")
    assert (tmp_path / "a.txt").read_text() == "a\n"


def test_a_snapshot_ref_that_changed_after_planning_is_kept(tmp_path):
    run = repository(tmp_path)
    first, second = old_snapshot(run, 40, "first"), old_snapshot(run, 41, "second")
    rows = cleanup.plan(tmp_path, days=30)
    assert {row["commit"] for row in rows} == {first, second}
    run("update-ref", SNAPSHOTS + first, run("rev-parse", "HEAD"))
    cleanup.apply(tmp_path, rows)
    assert snapshot_refs(run) == {SNAPSHOTS + first}


def test_cleanup_never_removes_refs_outside_the_snapshot_namespace(tmp_path):
    run = repository(tmp_path)
    head = run("rev-parse", "HEAD")
    for name in ("refs/heads/main", "refs/smok/other/" + head, SNAPSHOTS + "../../heads/main"):
        row = {"kind": "team snapshot ref", "ref": name, "commit": head, "bytes": 0}
        with pytest.raises(ToolError, match="snapshot namespace"):
            cleanup.apply(tmp_path, [row])
    # A snapshot ref is named after its own commit; a mismatched pair is refused too.
    old = old_snapshot(run, 40)
    with pytest.raises(ToolError, match="snapshot namespace"):
        cleanup.apply(
            tmp_path,
            [{"kind": "team snapshot ref", "ref": SNAPSHOTS + old, "commit": head, "bytes": 0}],
        )
    assert run("rev-parse", "refs/heads/main") == head and snapshot_refs(run) == {SNAPSHOTS + old}


def test_snapshot_refs_of_a_parent_repository_are_not_this_workspaces(tmp_path):
    run = repository(tmp_path)
    old = old_snapshot(run, 40)
    nested = tmp_path / "packages" / "app"
    nested.mkdir(parents=True)
    assert cleanup.plan(nested, days=30) == []
    row = {"kind": "team snapshot ref", "ref": SNAPSHOTS + old, "commit": old, "bytes": 0}
    with pytest.raises(ToolError, match="this workspace's repository"):
        cleanup.apply(nested, [row])
    assert snapshot_refs(run) == {SNAPSHOTS + old}
    # A workspace without Git has nothing to list and does not fail.
    assert cleanup.plan(tmp_path.parent / "missing", days=30) == []


def test_cli_lists_snapshot_refs_and_removes_them_only_on_apply(tmp_path, monkeypatch, capsys):
    from smok import cli

    run = repository(tmp_path)
    old = old_snapshot(run, 40)
    monkeypatch.setattr("sys.argv", ["smok", "-C", str(tmp_path), "--cleanup"])
    assert cli.main() == 0
    output = capsys.readouterr().out
    assert "team snapshot ref: 1 item(s)" in output and "Nothing was removed" in output
    assert snapshot_refs(run) == {SNAPSHOTS + old}
    monkeypatch.setattr("sys.argv", ["smok", "-C", str(tmp_path), "--cleanup-apply"])
    assert cli.main() == 0
    assert "Removed 1 item(s)" in capsys.readouterr().out and snapshot_refs(run) == set()
