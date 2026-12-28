"""Foreground checks and undo must see real files in exported and nested workspaces."""

import shutil

import pytest
from test_checkpoints import add_repository, git, init_repo
from test_loop import DONE, STOP, agent, call

from smok.checkpoints import Checkpoints
from smok.evidence import file_signature
from smok.permissions import allow
from smok.workbench import lab


def export_branch(root):
    init_repo(root)
    (root / ".gitignore").write_text(".smok/\nprivate.txt\n")
    (root / "source.py").write_text("before\n")
    checkpoints = Checkpoints(root)
    checkpoint = checkpoints.begin()
    checkpoints.finish()
    branch = root / ".smok" / "branches" / ("a" * 32)
    return checkpoints.branch_to(checkpoint, branch)


def test_ignored_parent_cannot_hide_branch_source_or_prevent_undo(tmp_path):
    branch = export_branch(tmp_path)
    (branch / "private.txt").write_text("ignored")
    (branch / ".env").write_text("secret")
    (branch / "external").symlink_to(tmp_path / "source.py")
    destination = tmp_path / "copy"
    destination.mkdir()
    files, _ = lab._capture(branch, destination)
    assert set(files) == {".gitignore", "source.py"}
    assert not (branch / ".git").exists()
    original = file_signature(branch)["signature"]
    checkpoints = Checkpoints(branch)
    checkpoints.begin()
    (branch / "source.py").write_text("after\n")
    assert file_signature(branch)["signature"] != original
    assert checkpoints.finish()["changes"] == ["source.py"]
    checkpoints.undo()
    assert file_signature(branch)["signature"] == original
    assert (branch / "source.py").read_text() == (tmp_path / "source.py").read_text()


async def test_checked_branch_rejects_a_check_before_a_later_shell_edit(tmp_path):
    branch = export_branch(tmp_path)
    check = "grep -q before source.py"
    coder = agent(
        branch,
        [
            [call("run_shell", {"command": check}), STOP],
            [call("run_shell", {"command": "printf changed > source.py"}), STOP],
            DONE,
        ],
        approver=allow,
        max_iterations=3,
    )
    try:
        events = [e async for e in coder.run("Check", required_checks=[check])]
        assert events[-1].data["reason"] == "checks_unmet"
        report = next(e.data for e in events if e.type == "required_checks")
        assert report["checks"] == [{"command": check, "status": "stale"}]
    finally:
        await coder.tools.close()


@pytest.mark.parametrize("outer_git,gitlink", [(True, True), (True, False), (False, False)])
def test_nested_source_is_compared_without_copying_ignored_files(tmp_path, outer_git, gitlink):
    root = tmp_path / "root"
    root.mkdir()
    if outer_git:
        init_repo(root)
    module = add_repository(root, "module", gitlink=gitlink)
    inner = add_repository(module, "nested")
    (inner / ".gitignore").write_text("private.txt\n")
    (inner / "private.txt").write_text("ignored")
    (inner / ".env").write_text("secret")
    (inner / "outside").symlink_to(tmp_path, target_is_directory=True)
    destination = tmp_path / "copy"
    destination.mkdir()
    files, _ = lab._capture(root, destination)
    assert set(files) == {"module/file.py", "module/nested/file.py", "module/nested/.gitignore"}
    original = file_signature(root)["signature"]
    (inner / "private.txt").write_text("different")
    assert file_signature(root)["signature"] == original
    (inner / "file.py").write_text("new source")
    assert file_signature(root)["signature"] != original


def test_incomplete_gitlink_and_redirected_metadata_cannot_claim_evidence(tmp_path):
    init_repo(tmp_path)
    module = add_repository(tmp_path, "module")
    shutil.rmtree(module / ".git")
    assert "signature" not in file_signature(tmp_path)
    (module / ".git").symlink_to(tmp_path / ".git", target_is_directory=True)
    assert "signature" not in file_signature(tmp_path)


def test_nested_sources_share_project_scan_limit(tmp_path, monkeypatch):
    init_repo(tmp_path)
    add_repository(tmp_path, "module")
    monkeypatch.setattr(lab, "MAX_FILES", 1)
    assert "signature" not in file_signature(tmp_path)


@pytest.mark.parametrize("with_git", [True, False])
def test_unreadable_directory_does_not_count_as_an_empty_workspace(tmp_path, monkeypatch, with_git):
    if with_git:
        init_repo(tmp_path)
        git = lab._git

        def partial_listing(*args, **kwargs):
            result = git(*args, **kwargs)
            result.stderr = b"warning: could not open directory 'src/': Permission denied"
            return result

        monkeypatch.setattr(lab, "_git", partial_listing)
    else:

        def inaccessible(*args, **kwargs):
            raise PermissionError("Unreadable directory")

        monkeypatch.setattr(lab.os, "scandir", inaccessible)
    assert "signature" not in file_signature(tmp_path)


def test_tracked_file_replaced_by_directory_is_not_mistaken_for_a_gitlink(tmp_path):
    init_repo(tmp_path)
    item = tmp_path / "module"
    item.write_text("before")
    git(tmp_path, "add", "module")
    item.unlink()
    item.mkdir()
    (item / "source.py").write_text("after")
    assert set(lab.fingerprint(tmp_path, "")["files"]) == {"module/source.py"}
