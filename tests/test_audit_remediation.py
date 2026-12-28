import sys

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup

from smok.diagnostics import command_runtime_check, diagnose
from smok.process import ProcessResult, capture
from smok.tools.files import ToolError
from smok.tools.shell import run_shell


async def test_process_records_elapsed_and_first_output_without_changing_deadline(tmp_path):
    result = await capture(
        [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(2)"],
        tmp_path,
        seconds=0.3,
    )
    assert result.timed_out and result.output == b"ready\n"
    assert 0 < result.first_output_seconds < result.elapsed_seconds < 1.5


async def test_silent_shell_timeout_explains_scope_and_never_retries(tmp_path):
    with pytest.raises(ToolError) as caught:
        await run_shell("printf x >> once; sleep 2", tmp_path, timeout_seconds=0.1)
    assert (tmp_path / "once").read_text() == "x"
    assert "No output arrived" in str(caught.value)
    assert "partial changes" in str(caught.value)
    assert "Backend: host" in str(caught.value)


async def test_runtime_probe_is_explicit_bounded_and_reports_slow_startup(tmp_path, monkeypatch):
    calls = []

    async def fake_capture(argv, root, **kwargs):
        calls.append((argv, root, kwargs))
        return ProcessResult(0, b"smok-runtime-ready\n", False, False, 3.0, 2.9)

    monkeypatch.setattr("smok.diagnostics.capture", fake_capture)
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda name: "/bin/" + name)
    await diagnose(tmp_path, model="local/test")
    assert not calls
    report = await diagnose(tmp_path, model="local/test", runtime=True)
    check = next(row for row in report["checks"] if row["id"] == "command_runtime")
    assert check["status"] == "warning" and "3.00s" in check["detail"]
    assert calls[0][0][0] == "/bin/python3"
    assert calls[0][1] == tmp_path and calls[0][2]["seconds"] == 5
    assert report["generation_requests"] == 0


async def test_runtime_probe_missing_interpreter_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.diagnostics.shutil.which", lambda name: None)
    report = await command_runtime_check(tmp_path)
    assert report["status"] == "warning" and "absolute" in report["remedy"]


def test_git_prerequisite_blocks_before_inference_and_initializes_only_on_request(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        status = client.get("/api/project/git").json()
        assert status["can_initialize"] and not status["ready"]
        response = client.post(
            f"/api/sessions/{identifier}/actions",
            json={
                "action": "council",
                "data": {"task": "work", "models": ["a", "b"]},
            },
        )
        assert response.status_code == 409 and "Initialize Git" in response.json()["detail"]
        assert service.sessions[identifier].agent.model.calls == 0
        assert not (tmp_path / ".git").exists()
        assert client.post("/api/project/git").json()["ready"]
        assert (tmp_path / ".git").is_dir()
        assert client.post("/api/project/git").json()["ready"]


def test_new_session_uses_discovered_default_when_no_user_choice(tmp_path, monkeypatch):
    service, app = setup(tmp_path)
    service.config.initial_model = None
    monkeypatch.delenv("SMOK_MODEL", raising=False)

    async def choose():
        return {"selector": "local/installed", "reason": "Installed", "automatic": True}

    monkeypatch.setattr(service.model_catalog, "default_selection", choose)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        response = client.post("/api/sessions", json={})
        assert response.status_code == 200
        assert service.sessions[response.json()["id"]].agent.config.name == "local/installed"
