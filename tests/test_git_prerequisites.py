"""A fresh project can opt in to Git without staging files or hiding setup failures."""

import subprocess

import pytest

from smok.team.worktrees import initialize_repository, repository_status, root_check, snapshot
from smok.tools.files import ToolError


def test_new_project_preflight_is_read_only_and_explains_user_action(tmp_path):
    (tmp_path / "PROJECT.md").write_text("My project brief")
    state = repository_status(tmp_path)
    assert state["state"] == "not_initialized"
    assert state["can_initialize"] and not state["ready"]
    assert "Initialize Git" in state["message"] and "Ordinary chat" in state["message"]
    with pytest.raises(ToolError, match="Initialize Git"):
        snapshot(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["PROJECT.md"]


def test_explicit_initialize_leaves_files_untracked_and_supports_first_snapshot(tmp_path):
    (tmp_path / "PROJECT.md").write_text("My project brief")
    assert initialize_repository(tmp_path)["ready"]
    assert (tmp_path / "PROJECT.md").read_text() == "My project brief"
    index = subprocess.run(["git", "ls-files"], cwd=tmp_path, capture_output=True, check=True)
    assert not index.stdout
    head = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"], cwd=tmp_path, capture_output=True
    )
    assert head.returncode != 0
    commit, tree = snapshot(tmp_path)
    assert commit and tree
    index = subprocess.run(["git", "ls-files"], cwd=tmp_path, capture_output=True, check=True)
    assert not index.stdout
    assert initialize_repository(tmp_path)["ready"]  # Idempotent, no second repository.


def test_nested_and_broken_repositories_are_not_silently_reinitialized(tmp_path):
    initialize_repository(tmp_path)
    child = tmp_path / "nested"
    child.mkdir()
    state = repository_status(child)
    assert state["state"] == "nested" and not state["can_initialize"]
    assert state["repository_root"] == str(tmp_path)
    with pytest.raises(ToolError, match="repository root"):
        initialize_repository(child)
    assert not (child / ".git").exists()
    broken = child / "broken"
    broken.mkdir()
    (broken / ".git").write_text("invalid git pointer")
    state = repository_status(broken)
    assert state["state"] == "unavailable" and not state["can_initialize"]
    with pytest.raises(ToolError, match="could not be read"):
        root_check(broken)
    assert (broken / ".git").read_text() == "invalid git pointer"
