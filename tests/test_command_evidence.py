"""Command receipts attribute bounded observations, never certify correctness."""

import copy
import json

import pytest

from smok.evidence import command_evidence, file_signature
from smok.gui.verification import (
    VerificationRecorder,
    empty_report,
    load_report,
    refresh_attribution,
    save_report,
)
from smok.settings import ProjectSettings
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import ToolCall

SESSION = "20261129T120000Z-12345678"


def receipt(root, evidence, **check_overrides):
    return {
        **empty_report(completion="complete"),
        "checks": [
            {
                "command": "printf done",
                "ok": True,
                "workspace": str(root),
                "source": "shell",
                "attribution": "Historical command",
                "file_evidence": evidence,
                **check_overrides,
            }
        ],
    }


async def execute(registry, command):
    prepared = registry.prepare(ToolCall("command", "run_shell", json.dumps({"command": command})))
    return await registry.execute(prepared, approved=True)


async def test_successful_arbitrary_command_matches_bytes_without_claiming_correctness(tmp_path):
    (tmp_path / "app.py").write_text("raise RuntimeError('broken application')\n")
    registry = ToolRegistry(Workspace(tmp_path))
    recorder = VerificationRecorder(tmp_path, "prompt")
    try:
        await execute(registry, "printf done")
        report = recorder.finish(registry.shell_evidence, "complete")
    finally:
        await registry.close()
    assert report["checks"][0]["matches_current_files"] is True
    assert report["current_file_checks"] == 1
    assert report["final_bytes_verified"] is False
    assert "correctness" in report["checks"][0]["attribution"]
    assert "correctness" in report["detail"]


async def test_command_which_changes_source_has_no_stable_file_attribution(tmp_path):
    (tmp_path / "source.py").write_text("before\n")
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        await execute(registry, "printf after > source.py")
        recorded = registry.shell_evidence[0]
    finally:
        await registry.close()
    assert recorded["ok"] is True
    assert recorded["file_evidence"].get("stable") is not True
    assert "changed" in recorded["file_evidence"]["reason"]
    report = refresh_attribution(tmp_path, receipt(tmp_path, recorded["file_evidence"]))
    assert report["checks"][0]["matches_current_files"] is False
    assert report["current_file_checks"] == 0


async def test_denied_command_creates_no_execution_receipt_or_file(tmp_path):
    registry = ToolRegistry(Workspace(tmp_path))
    pending = registry.prepare(
        ToolCall("command", "run_shell", json.dumps({"command": "printf changed > source.py"}))
    )
    try:
        with pytest.raises(ToolError, match="Permission denied"):
            await registry.execute(pending, approved=False)
        assert registry.shell_evidence == []
        assert not (tmp_path / "source.py").exists()
    finally:
        await registry.close()


def test_saved_receipt_is_recompared_after_restart_and_external_edit(tmp_path):
    source = tmp_path / "source.py"
    source.write_text("original\n")
    signature = file_signature(tmp_path)
    report = refresh_attribution(
        tmp_path, receipt(tmp_path, command_evidence(signature, signature))
    )
    assert report["current_file_checks"] == 1
    save_report(tmp_path, SESSION, report)
    source.write_text("edited outside Smok\n")
    restarted = refresh_attribution(tmp_path, load_report(tmp_path, SESSION))
    assert restarted["current_file_checks"] == 0
    assert restarted["checks"][0]["matches_current_files"] is False
    assert restarted["final_bytes_verified"] is False
    # The original persisted observation remains historical; a refresh is not a write.
    assert (
        load_report(tmp_path, SESSION)["checks"][0]["file_evidence"]
        == report["checks"][0]["file_evidence"]
    )


def test_observed_environment_change_invalidates_receipt_without_source_edit(tmp_path, monkeypatch):
    monkeypatch.setenv("LC_ALL", "C")
    signature = file_signature(tmp_path)
    report = receipt(tmp_path, command_evidence(signature, signature))
    assert refresh_attribution(tmp_path, report)["current_file_checks"] == 1
    monkeypatch.setenv("LC_ALL", "POSIX")
    assert refresh_attribution(tmp_path, report)["current_file_checks"] == 0


@pytest.mark.parametrize("saved_background,live_background", [(True, False), (False, True)])
def test_unfinished_background_activity_blocks_current_attribution(
    tmp_path, saved_background, live_background
):
    signature = file_signature(tmp_path)
    report = receipt(tmp_path, command_evidence(signature, signature))
    report["background_running"] = saved_background
    refreshed = refresh_attribution(tmp_path, report, background_running=live_background)
    assert refreshed["current_file_checks"] == 0
    assert refreshed["checks"][0]["matches_current_files"] is False


@pytest.mark.parametrize("failure", ["Exit code: 7\nfailed", "Timed out after 30s\npartial"])
async def test_failed_and_timed_out_commands_never_gain_success_attribution(
    tmp_path, monkeypatch, failure
):
    async def fail(**kwargs):
        raise ToolError(failure)

    monkeypatch.setattr("smok.tools.registry.run_shell", fail)
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        with pytest.raises(ToolError, match=failure.splitlines()[0]):
            await execute(registry, "check")
        record = registry.shell_evidence[0]
    finally:
        await registry.close()
    assert record["ok"] is False
    assert "file_evidence" not in record


async def test_source_scan_limit_does_not_prevent_command_or_invent_attribution(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("smok.workbench.lab.MAX_FILE", 1)
    (tmp_path / "source.py").write_text("too large for this test limit")
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        assert "done" in await execute(registry, "printf done")
        record = registry.shell_evidence[0]
    finally:
        await registry.close()
    assert record["ok"] is True
    assert record["file_evidence"].get("stable") is not True
    assert "could not be compared" in record["file_evidence"]["reason"]


@pytest.mark.parametrize(
    "failure", [OSError("private path"), ValueError("private detail"), ToolError("private")]
)
def test_scan_failure_returns_bounded_unavailable_evidence(tmp_path, monkeypatch, failure):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr("smok.workbench.lab.fingerprint", fail)
    result = file_signature(tmp_path)
    assert set(result) == {"reason"}
    assert "private" not in result["reason"]


def test_refresh_scan_failure_clears_previously_current_receipt(tmp_path, monkeypatch):
    signature = file_signature(tmp_path)
    report = refresh_attribution(
        tmp_path, receipt(tmp_path, command_evidence(signature, signature))
    )
    original = copy.deepcopy(report)
    monkeypatch.setattr(
        "smok.gui.verification.file_signature",
        lambda root, settings=None: {"reason": "unavailable"},
    )
    refreshed = refresh_attribution(tmp_path, report)
    assert refreshed["current_file_checks"] == 0
    assert refreshed["checks"][0]["matches_current_files"] is False
    assert report == original


@pytest.mark.parametrize(
    "saved",
    [None, [], "bad", {}, {"signature": 4}, {"signature": "f" * 63}, {"signature": "g" * 64}],
)
def test_malformed_saved_file_evidence_cannot_claim_freshness(tmp_path, saved):
    report = receipt(tmp_path, saved, matches_current_files=True)
    report["current_file_checks"] = 99
    save_report(tmp_path, SESSION, report)
    refreshed = refresh_attribution(tmp_path, load_report(tmp_path, SESSION))
    assert refreshed.get("current_file_checks", 0) == 0
    assert not any(row.get("matches_current_files") for row in refreshed["checks"])
    assert refreshed["final_bytes_verified"] is False


@pytest.mark.parametrize("source", ["shell", "background", "hook", "worker"])
def test_legacy_or_unattributed_saved_rows_cannot_reuse_derived_freshness(tmp_path, source):
    report = receipt(tmp_path, None, source=source, matches_current_files=True)
    del report["checks"][0]["file_evidence"]
    report.update(current_file_checks=1, final_bytes_verified=True)
    save_report(tmp_path, SESSION, report)
    refreshed = refresh_attribution(tmp_path, load_report(tmp_path, SESSION))
    assert refreshed.get("current_file_checks", 0) == 0
    assert not refreshed["checks"][0].get("matches_current_files", False)
    assert refreshed["final_bytes_verified"] is False


def test_current_count_excludes_stale_flags_on_other_saved_rows(tmp_path):
    signature = file_signature(tmp_path)
    report = receipt(tmp_path, command_evidence(signature, signature))
    report["checks"].append(
        {
            "command": "historical hook",
            "ok": True,
            "source": "hook",
            "workspace": str(tmp_path),
            "matches_current_files": True,
            "attribution": "Historical observation",
        }
    )
    refreshed = refresh_attribution(tmp_path, report)
    assert refreshed["current_file_checks"] == 1
    assert not refreshed["checks"][1].get("matches_current_files", False)


@pytest.mark.parametrize(
    "overrides",
    [
        {"ok": False},
        {"source": "worker"},
        {"source": "hook"},
        {"source": "background"},
        {"workspace": "/a/different/workspace"},
    ],
)
def test_saved_fingerprint_requires_successful_shell_in_same_workspace(tmp_path, overrides):
    signature = file_signature(tmp_path)
    report = receipt(tmp_path, command_evidence(signature, signature), **overrides)
    refreshed = refresh_attribution(tmp_path, report)
    assert refreshed["current_file_checks"] == 0
    assert refreshed["checks"][0]["matches_current_files"] is False


async def test_command_fingerprint_uses_actual_execution_settings(tmp_path, monkeypatch):
    settings = ProjectSettings(tmp_path, data={"sandbox": {"backend": "docker"}})

    async def succeed(**kwargs):
        assert kwargs["sandbox"].backend == "docker"
        return "Exit code: 0\n"

    monkeypatch.setattr("smok.tools.registry.run_shell", succeed)
    registry = ToolRegistry(Workspace(tmp_path), settings=settings)
    try:
        await execute(registry, "true")
        observed = registry.shell_evidence[0]["file_evidence"]
    finally:
        await registry.close()
    expected = file_signature(tmp_path, settings)
    default_host = file_signature(tmp_path)
    assert expected["signature"] != default_host["signature"]
    assert observed["signature"] == expected["signature"]
