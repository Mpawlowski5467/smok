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


async def test_compare_measures_copies_and_never_changes_original(tmp_path):
    (tmp_path / "a.txt").write_text("before\n")
    original = (tmp_path / "a.txt").read_bytes()
    seen = []

    async def approve(request):
        seen.append(request.permission_data())
        return True

    result = await Lab(tmp_path).run(
        "compare",
        {
            "command": python(
                "from pathlib import Path; print(Path('a.txt').read_text()); "
                "Path('a.txt').write_text('changed')"
            ),
            "variants": [
                {"label": "old"},
                {"label": "new", "patch": patch("a.txt", "before\n", "after\n")},
            ],
        },
        approve,
    )
    assert result["status"] == "measured"
    assert result["same_observed_output"] is False
    assert "before" in result["runs"][0]["output"]
    assert "after" in result["runs"][1]["output"]
    assert all(run["check_changed_source"] for run in result["runs"])
    assert (tmp_path / "a.txt").read_bytes() == original
    assert len(seen) == 2 and all(item["workspace"] != str(tmp_path) for item in seen)


async def test_session_ask_overrides_project_full_auto(tmp_path):
    settings = ProjectSettings(tmp_path, data={"permissions": "full-auto"})
    result = await Lab(tmp_path, settings, permission_mode="ask").run("failure", {})
    assert result["result"]["status"] == "denied"
    assert result["status"] == "inconclusive"


async def test_remembered_lab_command_remains_bound_to_backend(tmp_path):
    settings = ProjectSettings(tmp_path)
    requests = []

    async def remember(request):
        requests.append(request)
        return "always"

    result = await Lab(tmp_path, settings).run(
        "compare",
        {
            "command": "printf same",
            "variants": [{}, {}],
        },
        remember,
    )
    assert result["same_observed_output"]
    assert len(requests) == 1
    assert settings.rules[0]["sandbox"]["backend"] == "host"


async def test_hypotheses_measure_observations_and_overlap_is_inconclusive(tmp_path):
    data = {
        "command": "printf 'cache-miss\\n'",
        "hypotheses": [
            {"title": "Cache", "expect": {"exit_code": 0, "contains": "cache-miss"}},
            {"title": "Retry", "expect": {"exit_code": 1}},
        ],
    }
    result = await Lab(tmp_path).run("hypotheses", data, allow)
    assert result["supported_prediction"] == 0
    data["hypotheses"][1]["expect"] = {"exit_code": 0}
    result = await Lab(tmp_path).run("hypotheses", data, allow)
    assert result["status"] == "inconclusive"
    assert result["supported_prediction"] is None


async def test_promise_bound_to_source_and_break_fixture(tmp_path):
    (tmp_path / "value.txt").write_text("good\n")
    command = python("from pathlib import Path; assert Path('value.txt').read_text() == 'good\\n'")
    result = await Lab(tmp_path).run(
        "promise",
        {
            "command": command,
            "broken_patch": patch("value.txt", "good\n", "bad\n"),
        },
        allow,
    )
    assert result["status"] == "passed"
    assert result["detects_deliberate_break"]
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


async def test_checkpoint_compare_and_conservative_undo_preserve_later_work(tmp_path):
    path = tmp_path / "example.txt"
    before = "first\n" + "context\n" * 10 + "last\n"
    after = before.replace("first", "changed")
    path.write_text(before)
    checkpoints = Checkpoints(tmp_path)
    checkpoints.begin()
    path.write_text(after)
    checkpoints.finish()
    path.write_text(after.replace("last", "later user work"))
    compare = await Lab(tmp_path).run(
        "compare",
        {
            "command": "head -n 1 example.txt",
            "variants": [
                {"source": {"type": "checkpoint", "id": 1, "side": "before"}},
                {"source": {"type": "current"}},
            ],
        },
        allow,
    )
    assert "first" in compare["runs"][0]["output"]
    assert "changed" in compare["runs"][1]["output"]
    result = await Lab(tmp_path).run("undo", {"checkpoint": 1, "paths": ["example.txt"]})
    assert result["status"] == "preview"
    assert "-changed" in result["patch"] and "+first" in result["patch"]
    assert "later user work" in path.read_text() and "changed" in path.read_text()
    assert result["applied"] is False
    path.write_text(path.read_text().replace("changed", "overlapping user work"))
    conflicted = await Lab(tmp_path).run("undo", {"checkpoint": 1, "paths": ["example.txt"]})
    assert conflicted["status"] == "conflict"
    assert not conflicted["patch"]


async def test_consumer_rehearsal_checks_registered_local_copy(tmp_path):
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    (consumer / "value.txt").write_text("before\n")
    result = await Lab(tmp_path).run(
        "consumers",
        {
            "consumers": [
                {"id": "one", "name": "One", "path": "consumer", "check": "cat value.txt"}
            ],
            "patch": patch("value.txt", "before\n", "after\n"),
        },
        allow,
    )
    assert result["status"] == "passed"
    assert "before" in result["runs"][0]["baseline"]["output"]
    assert "after" in result["runs"][0]["result"]["output"]
    assert (consumer / "value.txt").read_text() == "before\n"


@pytest.mark.parametrize("scenario", ["failed_command", "server_exit", "interrupted_process"])
async def test_owned_failure_fixtures_are_observed(tmp_path, scenario):
    result = await Lab(tmp_path).run("failure", {"scenario": scenario}, allow)
    assert result["status"] == "passed", result
    assert not list(tmp_path.glob("fixture.py"))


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


async def test_patch_cannot_target_protected_metadata_or_escape(tmp_path):
    for name in (".smok/settings.json", "../outside", ".env"):
        with pytest.raises(ValueError):
            await Lab(tmp_path).run(
                "compare",
                {"command": "true", "variants": [{}, {"patch": patch(name, "x\n", "y\n")}]},
                allow,
            )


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


async def test_frozen_failure_fixture_uses_external_python_not_sidecar(tmp_path, monkeypatch):
    interpreter = sys.executable
    which = lab_module.shutil.which
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/invalid/smok-server")
    monkeypatch.setattr(
        lab_module.shutil, "which", lambda name: interpreter if name == "python3" else which(name)
    )
    result = await Lab(tmp_path).run("failure", {"scenario": "failed_command"}, allow)
    assert result["status"] == "passed"
    assert "/invalid/smok-server" not in result["result"]["command"]
    monkeypatch.setattr(lab_module.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError, match="Python 3 on PATH"):
        await Lab(tmp_path).run("failure", {}, allow)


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
