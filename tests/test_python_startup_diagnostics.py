import json
import re

import pytest

from smok.diagnostics import command_runtime_check, diagnose
from smok.process import ProcessResult


def trace_output(argv, *records, noise=""):
    marker = re.search(r"marker = '(smok-startup-[a-f0-9]+:)'", argv[-1]).group(1)
    return (noise + "".join(marker + repr(record) + "\n" for record in records)).encode()


async def test_fast_startup_skips_trace_and_diagnostics_remain_explicit(tmp_path, monkeypatch):
    calls = []

    async def capture(argv, root, **options):
        calls.append((argv, root, options))
        return ProcessResult(0, b"smok-runtime-ready\n", False, False, 0.1, 0.09)

    monkeypatch.setattr("smok.diagnostics.capture", capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda name: "/bin/" + name)
    report = await diagnose(tmp_path, model="local/test")
    assert not calls and not list(tmp_path.iterdir())
    assert any(row["id"] == "python_environment" for row in report["checks"])
    check = await command_runtime_check(tmp_path)
    assert check["status"] == "ok" and len(calls) == 1
    options = dict(calls[0][2])
    assert "PATH" in options.pop("env")  # the caller's environment, minus provider keys
    assert options == {"seconds": 5, "limit": 2000}


@pytest.mark.parametrize("first_timed_out", [False, True])
async def test_slow_or_failed_startup_attributes_directory_without_raw_output(
    tmp_path, monkeypatch, first_timed_out
):
    calls = []

    async def capture(argv, root, **options):
        calls.append((argv, root, options))
        if len(calls) == 1:
            return ProcessResult(
                -9 if first_timed_out else 0,
                b"raw-initial-secret" if first_timed_out else b"smok-runtime-ready\n",
                False,
                first_timed_out,
                5 if first_timed_out else 0.6,
            )
        output = trace_output(
            argv,
            ("start", "/unrelated/editable-project"),
            ("end", "/unrelated/editable-project", 1.47),
            ("complete",),
            noise="PRIVATE_ENV=do-not-reflect\n",
        )
        return ProcessResult(0, output, False, False, 1.5)

    monkeypatch.setattr("smok.diagnostics.capture", capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda _: "/bin/python3")
    check = await command_runtime_check(tmp_path)
    assert check["status"] == "warning"
    assert "1.47s listing '/unrelated/editable-project'" in check["detail"]
    assert "does not establish why" in check["detail"]
    assert len(calls) == 2 and calls[1][0][1:3] == ["-S", "-c"]
    assert all(row[2]["seconds"] == 5 for row in calls)
    assert calls[1][2]["limit"] == 16_000
    assert "PRIVATE_ENV" not in json.dumps(check) and "secret" not in json.dumps(check)


async def test_trace_timeout_reports_last_unfinished_directory(tmp_path, monkeypatch):
    calls = 0

    async def capture(argv, root, **options):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ProcessResult(-9, b"", False, True, 5)
        output = trace_output(
            argv,
            ("start", "/already-checked"),
            ("end", "/already-checked", 0.001),
            ("start", "/still-opening"),
        )
        return ProcessResult(-9, output, False, True, 5)

    monkeypatch.setattr("smok.diagnostics.capture", capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda _: "/bin/python3")
    check = await command_runtime_check(tmp_path)
    assert "still listing '/still-opening'" in check["detail"]
    assert "5s deadline" in check["detail"] and calls == 2


async def test_selected_project_environment_is_used_for_both_probes(tmp_path, monkeypatch):
    environment = {"PATH": "/project/.venv/bin:/bin", "PRIVATE_TOKEN": "never-show"}
    calls = []

    def which(name, *, path):
        assert name == "python3" and path == environment["PATH"]
        return "/project/.venv/bin/python3"

    async def capture(argv, root, **options):
        calls.append((argv, options))
        output = b"smok-runtime-ready\n" if len(calls) == 1 else trace_output(argv, ("complete",))
        return ProcessResult(0, output, False, False, 0.6)

    monkeypatch.setattr("smok.python_runtime.command_environment", lambda _: environment)
    monkeypatch.setattr("smok.diagnostics.shutil.which", which)
    monkeypatch.setattr("smok.diagnostics.capture", capture)
    check = await command_runtime_check(tmp_path)
    assert len(calls) == 2
    assert all(argv[0] == "/project/.venv/bin/python3" for argv, _ in calls)
    assert all(options["env"] == environment for _, options in calls)
    assert "never-show" not in json.dumps(check)
    assert "did not reproduce" in check["detail"]


async def test_invalid_selected_environment_never_falls_back(tmp_path, monkeypatch):
    def invalid(_):
        raise ValueError("broken environment")

    async def unexpected(*args, **kwargs):
        pytest.fail("An invalid selected environment must not launch system Python")

    monkeypatch.setattr("smok.python_runtime.command_environment", invalid)
    monkeypatch.setattr("smok.diagnostics.capture", unexpected)
    check = await command_runtime_check(tmp_path)
    assert check["status"] == "error" and "environment" in check["detail"]


async def test_malformed_trace_records_are_ignored(tmp_path, monkeypatch):
    calls = 0

    async def capture(argv, root, **options):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ProcessResult(1, b"secret-runtime-error", False, False, 0.1)
        output = trace_output(
            argv,
            ("end", "/bad-value", "secret-value"),
            ("end", "/negative-time", -3),
            ("end", "/bool-time", True),
            ("end", "/huge-time", 10**500),
            ("end", "/unpaired", 3.0),
            ("complete",),
        )
        return ProcessResult(0, output, False, False, 0.1)

    monkeypatch.setattr("smok.diagnostics.capture", capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda _: "/bin/python3")
    check = await command_runtime_check(tmp_path)
    assert "did not reproduce" in check["detail"]
    assert "secret" not in json.dumps(check) and "/bad-value" not in json.dumps(check)


async def test_truncated_trace_does_not_claim_last_record_is_current_directory(
    tmp_path, monkeypatch
):
    calls = 0

    async def capture(argv, root, **options):
        nonlocal calls
        calls += 1
        if calls == 1:
            return ProcessResult(-9, b"", False, True, 5)
        output = trace_output(argv, ("start", "/possibly-already-finished"))
        return ProcessResult(-9, output, True, True, 5)

    monkeypatch.setattr("smok.diagnostics.capture", capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda _: "/bin/python3")
    check = await command_runtime_check(tmp_path)
    assert "attribution is incomplete" in check["detail"]
    assert "still listing" not in check["detail"]
