import asyncio
import os
import random
import shutil
import subprocess
import time

import pytest
from test_loop import DONE, STOP, ScriptedModel, call

from smok.checkpoints import Checkpoints
from smok.loop import Agent
from smok.permissions import allow
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True).stdout


def init_repo(root):
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")


def test_undo_preserves_dirty_staged_files_head_and_index(tmp_path):
    init_repo(tmp_path)
    file = tmp_path / "a"
    file.write_text("committed\n")
    git(tmp_path, "add", "a")
    git(tmp_path, "commit", "-qm", "baseline")
    file.write_text("staged\n")
    git(tmp_path, "add", "a")
    file.write_text("user dirty work\n")
    head = git(tmp_path, "rev-parse", "HEAD")
    index = (tmp_path / ".git/index").read_bytes()
    checkpoints = Checkpoints(tmp_path)
    assert checkpoints.begin() == 1
    file.write_text("agent change\n")
    (tmp_path / "new").write_text("created by agent")
    signature, diff, paths = checkpoints.review()
    assert signature and set(paths) == {"a", "new"}
    assert "-user dirty work" in diff and "+agent change" in diff
    record = checkpoints.finish()
    assert set(record["changes"]) == {"a", "new"}
    assert (tmp_path / ".git/index").read_bytes() == index
    assert git(tmp_path, "rev-parse", "HEAD") == head
    (tmp_path / "unrelated").write_text("user added after turn")
    checkpoints.undo()
    assert file.read_text() == "user dirty work\n"
    assert not (tmp_path / "new").exists()
    assert (tmp_path / "unrelated").read_text() == "user added after turn"
    assert (tmp_path / ".git/index").read_bytes() == index
    assert git(tmp_path, "rev-parse", "HEAD") == head
    assert checkpoints.list()[0]["undone"]


def test_non_git_workspace_handles_deleted_files_modes_symlinks_and_multiple_undos(tmp_path):
    file = tmp_path / "script"
    file.write_text("original")
    file.chmod(0o755)
    (tmp_path / "link").symlink_to("script")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    file.unlink()
    (tmp_path / "link").unlink()
    (tmp_path / "link").write_text("replaced link")
    checkpoints.finish()
    checkpoints.begin()
    (tmp_path / "second").write_text("second turn")
    checkpoints.finish()
    assert checkpoints.undo()["id"] == 2
    assert not (tmp_path / "second").exists()
    assert checkpoints.undo()["id"] == 1
    assert file.read_text() == "original"
    assert file.stat().st_mode & 0o777 == 0o755
    assert os.readlink(tmp_path / "link") == "script"
    with pytest.raises(ToolError, match="No completed changes"):
        checkpoints.undo()


def test_undo_preflights_all_files_before_restoring_any(tmp_path):
    for name in ["a", "z"]:
        (tmp_path / name).write_text("original")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    for name in ["a", "z"]:
        (tmp_path / name).write_text("agent")
    checkpoints.finish()
    (tmp_path / "z").write_text("later user edit")
    with pytest.raises(ToolError, match="files changed since"):
        checkpoints.undo()
    assert (tmp_path / "a").read_text() == "agent"
    assert (tmp_path / "z").read_text() == "later user edit"
    assert not checkpoints.list()[0]["undone"]


def test_shadow_git_respects_ignore_and_excludes_metadata(tmp_path):
    (tmp_path / ".gitignore").write_text("ignored\n")
    (tmp_path / "ignored").write_text("not included")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    assert set(checkpoints.pending["before"]["entries"]) == {".gitignore"}
    (tmp_path / "ignored").write_text("still excluded")
    assert checkpoints.finish()["changes"] == []


def test_checkpoint_subdirectory_never_captures_parent_repo_files(tmp_path):
    init_repo(tmp_path)
    (tmp_path / "outside").write_text("outside")
    git(tmp_path, "add", "outside")
    root = tmp_path / "subdir"
    root.mkdir()
    (root / "inside").write_text("inside")
    git(tmp_path, "add", "subdir/inside")
    checkpoints = Checkpoints(root)
    checkpoints.begin()
    assert set(checkpoints.pending["before"]["entries"]) == {"inside"}
    (root / "inside").write_text("changed")
    checkpoints.finish()
    checkpoints.undo()
    assert (root / "inside").read_text() == "inside"


def test_workspace_lock_and_abandoned_checkpoint(tmp_path):
    first, second = Checkpoints(tmp_path), Checkpoints(tmp_path)
    first.begin()
    with pytest.raises(ToolError, match="Another Smok turn"):
        second.begin()
    first._release()  # simulate process exit without a final boundary
    with pytest.raises(ToolError, match="no end snapshot"):
        second.undo()
    second.begin()
    assert second.history[0]["abandoned"]
    second.finish()
    assert second.lock is None


def test_restore_rejects_replaced_parent_symlink(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src/a").write_text("original")
    checkpoints = Checkpoints(root)
    checkpoints.begin()
    (root / "src/a").write_text("agent")
    checkpoints.finish()
    (root / "src").rename(tmp_path / "moved")
    (root / "src").symlink_to(tmp_path / "moved")
    with pytest.raises(ToolError, match="escapes|symlink"):
        checkpoints.undo()
    assert (tmp_path / "moved/a").read_text() == "agent"


async def test_cancelled_turn_finishes_checkpoint_and_is_undoable(tmp_path):
    started = asyncio.Event()

    class Model:
        name = "fixture/cancel"

        async def stream(self, system, messages, tools):
            if len(messages) == 1:
                yield call("write_file", {"path": "a", "content": "new"})
                yield STOP
            else:
                started.set()
                await asyncio.Event().wait()

    checkpoints = Checkpoints(tmp_path)
    agent = Agent(
        Model(), ToolRegistry(Workspace(tmp_path)), checkpoints=checkpoints, approver=allow
    )

    async def consume():
        return [e async for e in agent.run("write and wait")]

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not agent.running and checkpoints.lock is None
    assert checkpoints.list()[0]["changes"] == ["a"]
    event = await agent.undo()
    assert event.type == "checkpoint_restored" and not (tmp_path / "a").exists()


async def test_self_check_uses_actual_changes_and_repeats_after_further_edits(tmp_path):
    model = ScriptedModel(
        [
            [call("write_file", {"path": "a", "content": "first"}), STOP],
            [call("read_file", {"path": "a"}), STOP],
            [call("run_shell", {"command": "cat a"}), STOP],
            [call("edit_file", {"path": "a", "old_text": "first", "new_text": "fixed"}), STOP],
            [call("run_shell", {"command": "cat a"}), STOP],
            DONE,
        ]
    )
    agent = Agent(
        model, ToolRegistry(Workspace(tmp_path)), checkpoints=Checkpoints(tmp_path), approver=allow
    )
    events = [e async for e in agent.run("Implement")]
    assert sum(e.type == "self_check_started" for e in events) == 2
    reviews = [
        m.content[0].text
        for m in agent.messages
        if m.role == "user"
        and hasattr(m.content[0], "text")
        and "recorded command results" in m.content[0].text
    ]
    assert len(reviews) == 1 and "+fixed" in reviews[0] and "+first" not in reviews[0]
    first_reviews = [
        b.text
        for m in model.histories[3]
        for b in m.content
        if getattr(b, "text", "").startswith("Review this diff")
    ]
    assert len(first_reviews) == 1 and "+first" in first_reviews[0]
    assert events[-1].data["reason"] == "complete"
    assert events[-2].type == "checkpoint_finished"
    assert (tmp_path / "a").read_text() == "fixed"


async def test_self_check_includes_shell_changes_and_failed_checks(tmp_path):
    model = ScriptedModel(
        [
            [call("run_shell", {"command": "printf new > a; exit 7"}), STOP],
            DONE,
            DONE,
        ]
    )
    agent = Agent(
        model, ToolRegistry(Workspace(tmp_path)), checkpoints=Checkpoints(tmp_path), approver=allow
    )
    events = [e async for e in agent.run("Implement")]
    review = next(e for e in events if e.type == "self_check_started")
    assert review.data["paths"] == ["a"]
    assert not review.data["checks"][0]["ok"]
    assert "Exit code: 7" in review.data["checks"][0]["output"]


async def test_self_check_skips_unchanged_turns_and_respects_iteration_limit(tmp_path):
    agent = Agent(
        ScriptedModel([DONE]), ToolRegistry(Workspace(tmp_path)), checkpoints=Checkpoints(tmp_path)
    )
    events = [e async for e in agent.run("Explain")]
    assert not any(e.type == "self_check_started" for e in events)
    agent.model = ScriptedModel([[call("write_file", {"path": "a", "content": "new"}), STOP], DONE])
    agent.approver = allow
    agent.max_iterations = 2
    events = [e async for e in agent.run("Implement")]
    assert events[-1].data["reason"] == "iteration_limit"
    assert any(e.type == "self_check_started" for e in events)
    assert agent.checkpoints.lock is None
    agent.model = ScriptedModel([[call("write_file", {"path": "b", "content": "new"}), STOP]])
    agent.max_iterations = 1
    events = [e async for e in agent.run("Another edit")]
    assert events[-1].data["reason"] == "iteration_limit"
    assert agent.checkpoints.lock is None


def test_changed_ignore_rule_does_not_hide_previously_snapshotted_file(tmp_path):
    (tmp_path / "a").write_text("before")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    (tmp_path / ".gitignore").write_text("a\n")
    (tmp_path / "a").write_text("after")
    record = checkpoints.finish()
    assert set(record["changes"]) == {".gitignore", "a"}
    checkpoints.undo()
    assert (tmp_path / "a").read_text() == "before"
    assert not (tmp_path / ".gitignore").exists()


def replace_node(path, kind):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    if kind == "directory":
        (path / "nested").mkdir(parents=True)
        (path / "nested/module.py").write_text("directory contents")
    elif kind == "symlink":
        path.symlink_to("elsewhere")
    else:
        path.write_text("file contents")


@pytest.mark.parametrize(
    "old,new",
    [
        ("file", "directory"),
        ("directory", "file"),
        ("symlink", "directory"),
        ("directory", "symlink"),
    ],
)
def test_checkpoint_type_transitions_restore_and_undo(tmp_path, old, new):
    path = tmp_path / "module"
    replace_node(path, old)
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    baseline = checkpoints.finish()["after"]["entries"]
    checkpoints.begin()
    replace_node(path, new)
    changed = checkpoints.finish()["after"]["entries"]
    assert baseline != changed
    checkpoints.restore_to(1)
    assert checkpoints._snapshot()["entries"] == baseline
    checkpoints.undo()  # Undo the restore itself, including its directory transitions.
    assert checkpoints._snapshot()["entries"] == changed
    checkpoints.undo()
    assert checkpoints._snapshot()["entries"] == baseline


@pytest.mark.parametrize("extra", ["new.txt", "ignored.txt", "empty-directory"])
def test_transition_undo_preserves_untracked_descendants(tmp_path, extra):
    path = tmp_path / "module"
    path.write_text("original")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    replace_node(path, "directory")
    checkpoints.finish()
    addition = path / extra
    if extra == "empty-directory":
        addition.mkdir()
    else:
        addition.write_text("later user work")
    with pytest.raises(ToolError, match="files changed since"):
        checkpoints.undo()
    assert addition.exists()
    assert (path / "nested/module.py").read_text() == "directory contents"


def test_transition_undo_rolls_back_after_restore_failure(tmp_path, monkeypatch):
    path = tmp_path / "module"
    replace_node(path, "directory")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    replace_node(path, "file")
    after = checkpoints.finish()["after"]["entries"]
    restore = checkpoints._restore
    failed = False

    def fail_once(name, entry):
        nonlocal failed
        if name.endswith("module.py") and not failed:
            failed = True
            raise OSError("injected restore failure")
        restore(name, entry)

    monkeypatch.setattr(checkpoints, "_restore", fail_once)
    with pytest.raises(OSError, match="injected"):
        checkpoints.undo()
    assert checkpoints._snapshot()["entries"] == after
    assert checkpoints.list()[0]["undone"] is False


def test_directory_replaced_by_external_symlink_never_snapshots_target(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("unrelated data")
    path = root / "module"
    replace_node(path, "directory")
    checkpoints = Checkpoints(root)
    checkpoints.begin()
    shutil.rmtree(path)
    path.symlink_to(outside, target_is_directory=True)
    after = checkpoints.finish()["after"]["entries"]
    assert set(after) == {"module"} and after["module"]["kind"] == "symlink"
    checkpoints.undo()
    assert (path / "nested/module.py").read_text() == "directory contents"
    assert (outside / "private.txt").read_text() == "unrelated data"


def test_empty_directory_transition_survives_later_turn_and_both_undos(tmp_path):
    path = tmp_path / "module"
    path.write_text("before")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    path.unlink()
    path.mkdir()
    record = checkpoints.finish()
    assert record["after"]["entries"]["module"] == {"kind": "directory"}
    checkpoints.begin()
    path.rmdir()
    path.write_text("later file")
    checkpoints.finish()
    checkpoints.undo()
    assert path.is_dir() and not list(path.iterdir())
    checkpoints.undo()
    assert path.read_text() == "before"


def test_empty_directory_transition_preserves_external_descendants(tmp_path):
    path = tmp_path / "module"
    path.write_text("before")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    path.unlink()
    path.mkdir()
    checkpoints.finish()
    (path / "user.txt").write_text("preserve")
    with pytest.raises(ToolError, match="files changed since"):
        checkpoints.undo()
    assert (path / "user.txt").read_text() == "preserve"


def add_repository(parent, name, *, gitlink=True):
    directory = parent / name
    directory.mkdir()
    init_repo(directory)
    (directory / "file.py").write_text("committed\n")
    git(directory, "add", "file.py")
    git(directory, "commit", "-qm", "fixture")
    if gitlink:
        commit = git(directory, "rev-parse", "HEAD").decode().strip()
        git(parent, "update-index", "--add", "--cacheinfo", "160000", commit, name)
    return directory


@pytest.mark.parametrize("outer_git", [False, True])
def test_checkpoint_captures_nested_repository_changes_without_modifying_indexes(
    tmp_path, outer_git
):
    if outer_git:
        init_repo(tmp_path)
    module = add_repository(tmp_path, "module", gitlink=outer_git)
    nested = add_repository(module, "nested")
    (module / ".gitignore").write_text("ignored.txt\n")
    (module / "ignored.txt").write_text("ignored private fixture")
    (module / "loose.txt").write_text("untracked before\n")
    (module / "file.py").write_text("dirty before\n")
    repositories = [module, nested] + ([tmp_path] if outer_git else [])
    indexes = {path: (path / ".git/index").read_bytes() for path in repositories}
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    (module / "file.py").write_text("changed\n")
    (nested / "file.py").write_text("nested changed\n")
    (module / "loose.txt").unlink()
    (nested / "new.txt").write_text("created\n")
    signature, diff, paths = checkpoints.review()
    assert signature and "+nested changed" in diff
    assert set(paths) == {
        "module/file.py",
        "module/loose.txt",
        "module/nested/file.py",
        "module/nested/new.txt",
    }
    record = checkpoints.finish()
    assert "module/ignored.txt" not in record["after"]["entries"]
    assert not any(".git" in path.split("/") for path in record["after"]["entries"])
    checkpoints.undo()
    assert (module / "file.py").read_text() == "dirty before\n"
    assert (module / "loose.txt").read_text() == "untracked before\n"
    assert (nested / "file.py").read_text() == "committed\n"
    assert not (nested / "new.txt").exists()
    assert (module / "ignored.txt").read_text() == "ignored private fixture"
    assert all((path / ".git/index").read_bytes() == raw for path, raw in indexes.items())


def test_submodule_listing_never_follows_an_outside_directory_link(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "private.txt").write_text("outside fixture")
    init_repo(root)
    module = add_repository(root, "module")
    (module / "outside").symlink_to(outside, target_is_directory=True)
    checkpoints = Checkpoints(root)
    checkpoints.begin()
    (module / "file.py").write_text("changed\n")
    record = checkpoints.finish()
    assert record["after"]["entries"]["module/outside"]["kind"] == "symlink"
    assert not any(name.startswith("module/outside/") for name in record["after"]["entries"])
    checkpoints.undo()
    assert (outside / "private.txt").read_text() == "outside fixture"


def test_checkpoint_handles_initialized_submodule_git_pointer_file(tmp_path):
    init_repo(tmp_path)
    module = add_repository(tmp_path, "module")
    metadata = tmp_path / ".git/modules/module"
    metadata.parent.mkdir()
    shutil.move(module / ".git", metadata)
    (module / ".git").write_text("gitdir: ../.git/modules/module\n")
    git(module, "config", "core.worktree", str(module))
    original_index = (metadata / "index").read_bytes()
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    (module / "file.py").write_text("changed\n")
    assert checkpoints.finish()["changes"] == ["module/file.py"]
    checkpoints.undo()
    assert (module / "file.py").read_text() == "committed\n"
    assert (module / ".git").is_file()
    assert (metadata / "index").read_bytes() == original_index


def test_uninitialized_submodule_is_empty_or_explicitly_refused(tmp_path):
    init_repo(tmp_path)
    module = add_repository(tmp_path, "module")
    shutil.rmtree(module)
    checkpoints = Checkpoints(tmp_path)
    # Missing and empty submodules have no source bytes to capture.
    checkpoints.begin()
    assert checkpoints.finish()["changes"] == []
    module.mkdir()
    checkpoints.begin()
    assert checkpoints.finish()["changes"] == []
    (module / "unavailable.txt").write_text("preserve local data")
    with pytest.raises(ToolError, match="Initialize or repair the submodule"):
        checkpoints.begin()
    assert checkpoints.lock is None
    assert (module / "unavailable.txt").read_text() == "preserve local data"


def turns(root, *contents):
    """One checkpoint per value written to a.txt; None is a message that changes nothing."""
    file = root / "a.txt"
    file.write_text("v0")
    checkpoints = Checkpoints(root)
    for text in contents:
        checkpoints.begin()
        if text is not None:
            file.write_text(text)
        checkpoints.finish()
    return checkpoints, file


def test_restore_after_undo_brings_the_work_back_at_the_first_try(tmp_path):
    """The undone change was followed by a message that changed nothing."""
    checkpoints, file = turns(tmp_path, "v1", None)
    checkpoints.undo()
    assert file.read_text() == "v0"
    assert checkpoints.restore_to(2)["changes"] == ["a.txt"]
    assert file.read_text() == "v1"
    checkpoints.undo()
    assert file.read_text() == "v0"


def test_restore_after_undo_reaches_an_older_checkpoint(tmp_path):
    """It was refused as "files changed outside Smok", which was not true."""
    checkpoints, file = turns(tmp_path, "v1", "v2", "v3", None)
    checkpoints.undo()
    checkpoints.undo()
    assert file.read_text() == "v1"
    assert checkpoints.restore_to(4)["changes"] == ["a.txt"]
    assert file.read_text() == "v3"
    checkpoints.undo()
    assert checkpoints.restore_to(1)["changes"] == []
    assert file.read_text() == "v1"


def test_an_undone_checkpoint_can_be_restored(tmp_path):
    checkpoints, file = turns(tmp_path, "v1", "v2")
    checkpoints.undo()
    checkpoints.undo()
    assert file.read_text() == "v0"
    assert checkpoints.restore_to(2)["restored_from"] == 2
    assert file.read_text() == "v2"
    # Restoring is a new checkpoint, so it can be undone and restored in its turn.
    checkpoints.undo()
    assert file.read_text() == "v0"
    checkpoints.restore_to(3)
    assert file.read_text() == "v2"


def test_restore_looks_past_a_change_undone_before_the_newest_checkpoint(tmp_path):
    """Undo 2, send a message that changes nothing, then undo 1 as well."""
    checkpoints, file = turns(tmp_path, "v1", "v2")
    checkpoints.undo()
    checkpoints.begin()
    checkpoints.finish()
    checkpoints.undo()
    assert file.read_text() == "v0"
    assert checkpoints.restore_to(3)["changes"] == ["a.txt"]
    assert file.read_text() == "v1"


def test_restore_is_not_misled_by_an_undone_deletion(tmp_path):
    """Undo 2 (a deletion) and 1 (the file), then send a message that changes nothing.

    The file is missing after all three, so the files alone do not tell what was undone.
    """
    checkpoints = Checkpoints(tmp_path)
    file = tmp_path / "a.txt"
    for change in (lambda: file.write_text("v1"), file.unlink):
        checkpoints.begin()
        change()
        checkpoints.finish()
    checkpoints.undo()
    checkpoints.undo()
    checkpoints.begin()
    checkpoints.finish()
    assert checkpoints.restore_to(1)["changes"] == ["a.txt"]
    assert file.read_text() == "v1"


def test_restore_after_undo_and_new_work_starts_from_the_files_as_they_are(tmp_path):
    checkpoints, file = turns(tmp_path, "v1", None)
    checkpoints.undo()
    for text in ("v1", None):  # The same change, made again.
        checkpoints.begin()
        if text:
            file.write_text(text)
        checkpoints.finish()
    assert checkpoints.restore_to(4)["changes"] == []
    assert file.read_text() == "v1"
    checkpoints.begin()
    file.write_text("v5")
    checkpoints.finish()
    checkpoints.restore_to(1)
    assert file.read_text() == "v1"


def test_restore_after_undo_still_refuses_a_change_made_outside_smok(tmp_path):
    checkpoints, file = turns(tmp_path, "v1", "v2", None)
    checkpoints.undo()
    file.write_text("mine")
    for identifier in (2, 3):
        with pytest.raises(ToolError, match=r"outside Smok: a\.txt"):
            checkpoints.restore_to(identifier)
    assert file.read_text() == "mine"


def test_restore_after_undo_matches_the_checkpoint_whatever_came_before(tmp_path):
    """Random messages, undos and restores: a restore always gives the checkpoint's files."""
    chance = random.Random(7)
    names = ["a.txt", "b.txt", "sub/c.txt"]
    checkpoints = Checkpoints(tmp_path)
    saved = {}

    def files():
        return {n: (tmp_path / n).read_text() for n in names if (tmp_path / n).exists()}

    for step in range(24):
        action = chance.choice(["change", "change", "nothing", "undo", "restore"])
        if action == "undo" and undoable(checkpoints):
            checkpoints.undo()
        elif action == "restore" and saved:
            identifier = chance.choice(list(saved))
            record = checkpoints.restore_to(identifier)
            assert files() == saved[identifier], (step, identifier)
            saved[record["id"]] = files()
        else:
            identifier = checkpoints.begin()
            if action == "change":
                path = tmp_path / chance.choice(names)
                if path.exists() and chance.random() < 0.3:
                    path.unlink()
                else:
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(str(chance.randrange(3)))  # Few values, so some repeat.
            checkpoints.finish()
            saved[identifier] = files()


def undoable(checkpoints):
    return any(item["changes"] and not item["undone"] for item in checkpoints.list())


def test_checkpoints_say_when_they_were_made_and_what_they_went_back_to(tmp_path):
    before = int(time.time())
    checkpoints, _ = turns(tmp_path, "v1", "v2")
    checkpoints.restore_to(1)
    rows = checkpoints.list()
    assert [row.get("restored_from") for row in rows] == [None, None, 1]
    assert all(before <= row["at"] <= time.time() for row in rows)
    # Those from before the time was kept are listed without one.
    del checkpoints.history[0]["at"]
    checkpoints._save()
    assert "at" not in Checkpoints(tmp_path).list()[0]


def test_what_a_restore_would_change_is_told_without_doing_it(tmp_path):
    checkpoints, file = turns(tmp_path, "v1", "v2", None)
    (tmp_path / "other.txt").write_text("mine")
    expected = {"id": 1, "changes": ["a.txt"], "unrestorable": []}
    assert checkpoints.restore_changes(1) == expected
    assert checkpoints.restore_changes(3)["changes"] == []
    assert file.read_text() == "v2" and len(checkpoints.list()) == 3
    assert checkpoints.restore_to(1)["changes"] == expected["changes"]
    with pytest.raises(ToolError, match="completed checkpoint"):
        checkpoints.restore_changes(9)


def test_making_the_store_smaller_keeps_what_an_ignored_file_said(tmp_path):
    init_repo(tmp_path)
    (tmp_path / ".gitignore").write_text(".env\n")
    secret = tmp_path / ".env"
    secret.write_text("A=1\n")
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    checkpoints.track(secret)
    secret.write_text("A=2\n")
    checkpoints.finish()
    checkpoints.compact()
    checkpoints.undo()
    assert secret.read_text() == "A=1\n"


def test_what_a_restore_would_change_is_refused_after_an_interrupted_message(tmp_path):
    checkpoints, _file = turns(tmp_path, "v1")
    checkpoints.begin()
    checkpoints._release()  # simulate process exit without a final boundary
    later = Checkpoints(tmp_path)
    later.begin()
    assert later.history[-1]["abandoned"]
    with pytest.raises(ToolError, match="interrupted checkpoint"):
        later.restore_changes(1)
    later.finish()
    for attempt in (later.restore_changes, later.restore_to):
        with pytest.raises(ToolError, match="interrupted checkpoint"):
            attempt(1)
