import difflib
import shlex
import sys

import pytest

from smok.checkpoints import Checkpoints
from smok.permissions import allow
from smok.settings import ProjectSettings
from smok.workbench import lab as lab_module
from smok.workbench.lab import Lab, _git, _patch, evidence_current, fingerprint


def python(code):
    return shlex.quote(sys.executable) + " -c " + shlex.quote(code)


def patch(name, old, new):
    return "".join(
        difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), fromfile="a/" + name, tofile="b/" + name
        )
    )


async def test_a_check_runs_in_a_copy_and_never_changes_the_original(tmp_path):
    (tmp_path / "a.txt").write_text("before\n")
    seen = []

    async def approve(request):
        seen.append(request.permission_data())
        return True

    change = "from pathlib import Path; Path('a.txt').write_text('changed')"
    result = await Lab(tmp_path).run("promise", {"command": python(change)}, approve)
    assert result["result"]["ok"] and result["source_unchanged"] is False
    assert (tmp_path / "a.txt").read_text() == "before\n"
    assert [item["workspace"] != str(tmp_path) for item in seen] == [True]


async def test_session_ask_overrides_project_full_auto(tmp_path):
    settings = ProjectSettings(tmp_path, data={"permissions": "full-auto"})
    lab = Lab(tmp_path, settings, permission_mode="ask")
    result = await lab.run("promise", {"command": "printf same"})
    assert result["result"]["status"] == "denied"
    assert result["status"] == "unverified"


async def test_remembered_lab_command_remains_bound_to_backend(tmp_path):
    settings = ProjectSettings(tmp_path)
    requests = []

    async def remember(request):
        requests.append(request)
        return "always"

    for _ in range(2):
        result = await Lab(tmp_path, settings).run("promise", {"command": "printf same"}, remember)
        assert result["result"]["ok"]
    assert len(requests) == 1
    assert settings.rules[0]["sandbox"]["backend"] == "host"


async def test_promise_bound_to_source(tmp_path):
    (tmp_path / "value.txt").write_text("good\n")
    command = python("from pathlib import Path; assert Path('value.txt').read_text() == 'good\\n'")
    result = await Lab(tmp_path).run("promise", {"command": command}, allow)
    assert result["status"] == "passed"
    assert result["final_bytes_verified"]
    assert evidence_current(tmp_path, result)["current"]
    (tmp_path / "value.txt").write_text("different\n")
    assert not evidence_current(tmp_path, result)["current"]
    assert result["evidence"]["command"] == command


async def test_promise_mutating_check_is_not_verified(tmp_path):
    (tmp_path / "value.txt").write_text("good\n")
    result = await Lab(tmp_path).run("promise", {"command": "printf bad > value.txt"}, allow)
    assert result["status"] == "unverified"
    assert not result["final_bytes_verified"]
    assert (tmp_path / "value.txt").read_text() == "good\n"


async def test_undoing_one_part_preserves_later_work(tmp_path):
    path = tmp_path / "example.txt"
    before = "first\n" + "context\n" * 10 + "last\n"
    after = before.replace("first", "changed")
    path.write_text(before)
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    path.write_text(after)
    checkpoints.finish()
    path.write_text(after.replace("last", "later user work"))
    data = {"checkpoint": 1, "paths": ["example.txt"], "command": "cat example.txt"}
    result = await Lab(tmp_path).run("undo", data, allow)
    assert result["status"] == "preview"
    # The command ran on the proposal, which is still only a proposal.
    assert "first" in result["result"]["output"]
    assert "later user work" in result["result"]["output"]
    assert "-changed" in result["patch"] and "+first" in result["patch"]
    assert "later user work" in path.read_text() and "changed" in path.read_text()
    assert result["applied"] is False
    path.write_text(path.read_text().replace("changed", "overlapping user work"))
    conflicted = await Lab(tmp_path).run("undo", {"checkpoint": 1, "paths": ["example.txt"]})
    assert conflicted["status"] == "conflict"
    assert not conflicted["patch"]


async def test_snapshot_rejects_symlink_and_secret_paths(tmp_path):
    (tmp_path / "visible").write_text("okay")
    (tmp_path / ".env").write_text("PRIVATE=never-copy")
    (tmp_path / "link").symlink_to("/etc/passwd")
    result = await Lab(tmp_path).run(
        "promise", {"command": "test ! -e .env && test ! -e link"}, allow
    )
    assert result["status"] == "passed"
    assert ".env" in result["evidence"]["excluded"]
    assert "link" in result["evidence"]["excluded"]
    assert "PRIVATE" not in str(result)


def test_patch_cannot_target_protected_metadata_or_escape(tmp_path):
    _git(tmp_path, ["init", "--quiet"])
    for name in (".smok/settings.json", "../outside", ".env"):
        with pytest.raises(ValueError):
            _patch(tmp_path, patch(name, "x\n", "y\n"))


@pytest.mark.parametrize(
    "kind,data",
    [
        ("undo", {"checkpoint": 1, "paths": ["../outside"]}),
        ("undo", {"checkpoint": 1, "paths": []}),
        ("undo", {"checkpoint": 0, "paths": ["a.txt"]}),
        ("promise", {"command": " "}),
        ("compare", {"command": "true", "variants": [{}, {}]}),
    ],
)
async def test_a_request_is_checked_before_anything_runs(tmp_path, kind, data):
    with pytest.raises(ValueError):
        await Lab(tmp_path).run(kind, data, allow)


def test_environment_fingerprint_excludes_secrets_but_tracks_execution_context(
    tmp_path, monkeypatch
):
    (tmp_path / "a").write_text("value")
    before = fingerprint(tmp_path, "true")
    monkeypatch.setenv("SECRET_API_KEY", "private-token")
    assert fingerprint(tmp_path, "true")["fingerprint"] == before["fingerprint"]
    monkeypatch.setenv("LC_ALL", "C")
    assert fingerprint(tmp_path, "true")["fingerprint"] != before["fingerprint"]


def test_copy_fails_closed_when_file_becomes_symlink_after_path_check(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    selected = root / "selected.txt"
    selected.write_text("workspace data")
    outside = tmp_path / "outside.txt"
    outside.write_text("never copied")
    resolve = lab_module._path

    def swap_after_check(directory, name):
        result = resolve(directory, name)
        if directory == root and name == "selected.txt":
            selected.unlink()
            selected.symlink_to(outside)
        return result

    monkeypatch.setattr(lab_module, "_path", swap_after_check)
    with pytest.raises(ValueError, match="unreadable"):
        fingerprint(root, "true")


@pytest.mark.parametrize(
    "before,after", [("one\ntwo", "one\nthree"), ("one\ntwo", "one\n"), ("a\fb\nc\n", "a\fd\nc\n")]
)
async def test_undo_handles_a_missing_final_newline_and_a_form_feed(tmp_path, before, after):
    path = tmp_path / "example.txt"
    path.write_text(before)
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    path.write_text(after)
    checkpoints.finish()
    result = await Lab(tmp_path).run("undo", {"checkpoint": 1, "paths": ["example.txt"]})
    assert result["status"] == "preview", result["detail"]
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "example.txt").write_text(after)
    _git(copy, ["init", "--quiet"])
    _patch(copy, result["patch"])
    assert (copy / "example.txt").read_text() == before


def test_results_shown_together_read_the_source_once(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("value = 1\n")
    reports = [{"evidence": fingerprint(tmp_path, command)} for command in ("one", "two")]
    reads = []
    capture = lab_module._capture
    monkeypatch.setattr(
        lab_module, "_capture", lambda *args, **more: reads.append(1) or capture(*args, **more)
    )
    observed = {}
    for report in reports:
        assert evidence_current(tmp_path, report, observed=observed)["current"]
    assert len(reads) == 1
    (tmp_path / "a.py").write_text("value = 2\n")
    assert not evidence_current(tmp_path, reports[0], observed={})["current"]
