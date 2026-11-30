"""Project Python API and live-session boundaries, without creating a real environment."""

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup, wait_for

from smok.gui.verification import empty_report, save_report
from smok.settings import ProjectSettings
from smok.state import state_path, write_json
from smok.types import ToolCall


@pytest.fixture
def python_backend(monkeypatch):
    calls = []

    def status(root):
        calls.append(("status", root))
        selected = ProjectSettings(root).python_environment == ".venv"
        return {"selected": selected, "available": selected, "path": str(root / ".venv")}

    def select(root, value):
        settings = ProjectSettings(root)
        settings.data["python_environment"] = value
        write_json(state_path(root, "settings.json"), settings.data)
        return status(root)

    async def enable(root):
        calls.append(("enable", root))
        return select(root, ".venv")

    def disable(root):
        calls.append(("disable", root))
        return select(root, None)

    monkeypatch.setattr("smok.python_runtime.status", status)
    monkeypatch.setattr("smok.python_runtime.enable", enable)
    monkeypatch.setattr("smok.python_runtime.disable", disable)
    return SimpleNamespace(calls=calls, enable=enable, disable=disable)


def test_project_python_requires_own_origin_and_authentication(tmp_path, python_backend):
    _, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        assert client.get("/api/project/python").status_code == 401
        assert client.post("/api/project/python", json={"enabled": True}).status_code == 401
        assert not python_backend.calls
        login(client)
        for method in ("GET", "POST"):
            response = client.request(
                method,
                "/api/project/python",
                headers={"origin": "https://unrelated.example"},
                **({"json": {"enabled": True}} if method == "POST" else {}),
            )
            assert response.status_code == 403
        client.headers.pop("origin")
        assert client.post("/api/project/python", json={"enabled": True}).status_code == 403
        assert not python_backend.calls


@pytest.mark.parametrize("body", [{}, {"enabled": "invalid"}, {"enabled": True, "path": "/tmp"}])
def test_project_python_rejects_invalid_mutations(tmp_path, python_backend, body):
    _, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert client.post("/api/project/python", json=body).status_code == 422
        assert not python_backend.calls


def test_project_python_get_is_read_only_and_selection_is_explicit(tmp_path, python_backend):
    service, app = setup(tmp_path)
    session = service.open()
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert not client.get("/api/project/python").json()["selected"]
        assert not client.get("/api/project/python").json()["selected"]
        assert [name for name, _ in python_backend.calls] == ["status", "status"]
        assert not (tmp_path / ".venv").exists()
        assert not state_path(tmp_path, "settings.json").exists()
        response = client.post("/api/project/python", json={"enabled": True})
        assert response.status_code == 200 and response.json()["selected"]
        assert session.agent.tools.settings.python_environment == ".venv"
        assert client.get("/api/project/python").json()["selected"]
        response = client.post("/api/project/python", json={"enabled": False})
        assert response.status_code == 200 and not response.json()["selected"]
        assert session.agent.tools.settings.python_environment is None
        assert not client.get("/api/project/python").json()["selected"]
        assert [name for name, _ in python_backend.calls if name != "status"] == [
            "enable",
            "disable",
        ]
        assert all(root == tmp_path for _, root in python_backend.calls)
        assert session.agent.model.calls == 0


@pytest.mark.parametrize("enabled", [True, False])
async def test_project_python_waits_for_active_actions(tmp_path, python_backend, enabled):
    service, _ = setup(tmp_path)
    session = service.open()
    pending = asyncio.create_task(asyncio.Event().wait())
    session.task = pending
    try:
        with pytest.raises(ValueError, match="active action"):
            await service.update_python_environment(enabled)
        assert not python_backend.calls and not service.updating
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        session.task = None
        await service.close()


@pytest.mark.parametrize("enabled", [True, False])
async def test_project_python_blocks_background_jobs_in_other_owned_roots(
    tmp_path, python_backend, enabled
):
    branch = tmp_path / "branch"
    branch.mkdir()
    service, _ = setup(tmp_path)
    session = service.open(root=branch)
    pending = asyncio.create_task(asyncio.Event().wait())
    session.agent.tools.jobs.jobs["fixture"] = {"task": pending}
    try:
        with pytest.raises(ValueError, match="Stop background processes"):
            await service.update_python_environment(enabled)
        assert not python_backend.calls and not service.updating
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await service.update_python_environment(enabled)
        assert any(name == ("enable" if enabled else "disable") for name, _ in python_backend.calls)
    finally:
        session.agent.tools.jobs.jobs.pop("fixture")
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await service.close()


async def test_project_python_does_not_enter_an_existing_settings_update(tmp_path, python_backend):
    service, _ = setup(tmp_path)
    service.updating = True
    try:
        with pytest.raises(ValueError, match="settings update"):
            await service.update_python_environment(True)
        assert not python_backend.calls and service.updating
    finally:
        service.updating = False
        await service.close()


async def test_project_python_refreshes_main_sessions_and_preserves_other_projects(
    tmp_path, python_backend
):
    main, branch, other = (tmp_path / name for name in ("main", "branch", "other"))
    for root in (main, branch, other):
        root.mkdir()
    write_json(state_path(main, "settings.json"), {"permissions": "auto-edit"})
    write_json(state_path(branch, "settings.json"), {"permissions": "ask"})
    service, _ = setup(main)
    other_service, _ = setup(other)
    sessions = [service.open(), service.open()]
    branch_session = service.open(root=branch)
    other_session = other_service.open()
    settings_objects = [session.agent.tools.settings for session in sessions]
    try:
        await service.update_python_environment(True)
        for session, previous in zip(sessions, settings_objects, strict=True):
            assert session.agent.tools.settings is previous
            assert previous.python_environment == ".venv"
            assert previous.data["python_environment"] == ".venv"
            assert previous.permission_mode == "auto-edit"
            assert session.agent.policy.settings is previous
        assert ProjectSettings(main).python_environment == ".venv"
        assert service.open().agent.tools.settings.python_environment == ".venv"
        assert branch_session.agent.tools.settings.python_environment is None
        assert other_session.agent.tools.settings.python_environment is None
        assert ProjectSettings(branch).python_environment is None
        assert ProjectSettings(other).python_environment is None
        assert all(root == main for _, root in python_backend.calls)
        await service.update_python_environment(False)
        assert all(session.agent.tools.settings.python_environment is None for session in sessions)
        assert ProjectSettings(main).permission_mode == "auto-edit"
    finally:
        await service.close()
        await other_service.close()


def test_checkpoint_branch_uses_origin_python_after_creation_and_restart(tmp_path, python_backend):
    from smok.python_runtime import command_environment

    (tmp_path / "hello.py").write_text("before\n")
    environment = tmp_path / ".venv"
    (environment / "bin").mkdir(parents=True)
    (environment / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    executable = environment / "bin" / "python3"
    executable.write_text("#!/bin/sh\nexit 99\n")
    executable.chmod(0o755)
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert client.post("/api/project/python", json={"enabled": True}).status_code == 200
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        assert client.patch(path, json={"permissions": "full-auto"}).status_code == 200
        assert (
            client.post(
                path + "/actions", json={"action": "prompt", "data": {"prompt": "edit hello"}}
            ).status_code
            == 202
        )
        wait_for(client, identifier, lambda view: not view["busy"])
        response = client.post(path + "/branch", json={"checkpoint": 1})
        assert response.status_code == 200, response.text
        branch = service.owned(response.json()["id"])
        branch_id = branch.id
        assert (branch.root / "hello.py").read_text() == "after\n"
        assert not (branch.root / ".venv").exists()
        assert branch.agent.tools.settings.python_environment == ".venv"
        assert branch.agent.tools.settings.python_environment_root == tmp_path
        assert command_environment(branch.agent.tools.settings)["VIRTUAL_ENV"] == str(environment)

        async def recorded_check():
            registry = branch.agent.tools
            prepared = registry.prepare(
                ToolCall("check", "run_shell", json.dumps({"command": "printf branch-check"}))
            )
            await registry.execute(prepared, approved=True)
            branch.verification = {
                **empty_report(completion="complete"),
                "checks": [
                    {
                        **registry.shell_evidence[-1],
                        "workspace": str(branch.root),
                        "source": "shell",
                    }
                ],
            }
            save_report(branch.root, branch.id, branch.verification)

        client.portal.call(recorded_check)
        verification_path = f"/api/sessions/{branch_id}/verification"
        assert client.get(verification_path).json()["current_file_checks"] == 1
        assert client.post("/api/project/python", json={"enabled": False}).status_code == 200
        assert branch.agent.tools.settings.python_environment is None
        assert command_environment(branch.agent.tools.settings) is None
        assert client.get(verification_path).json()["current_file_checks"] == 0
        assert client.post("/api/project/python", json={"enabled": True}).status_code == 200
        assert branch.agent.tools.settings.python_environment == ".venv"
        assert client.get(verification_path).json()["current_file_checks"] == 1

    restarted, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        # Watch-only receipts also need the origin's runtime before the chat is resumed.
        assert client.get(verification_path).json()["current_file_checks"] == 1
        response = client.post("/api/sessions", json={"resume": branch_id})
        assert response.status_code == 200, response.text
        branch = restarted.owned(branch_id)
        assert branch.agent.tools.settings.python_environment_root == tmp_path
        assert command_environment(branch.agent.tools.settings)["VIRTUAL_ENV"] == str(environment)
        assert client.get(verification_path).json()["current_file_checks"] == 1


@pytest.mark.parametrize("enabled", [True, False])
def test_failed_python_change_restores_service_availability(
    tmp_path, monkeypatch, python_backend, enabled
):
    async def fail_enable(_root):
        raise ValueError("simulated Python creation failure")

    def fail_disable(_root):
        raise ValueError("simulated Python selection failure")

    monkeypatch.setattr("smok.python_runtime.enable", fail_enable)
    monkeypatch.setattr("smok.python_runtime.disable", fail_disable)
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        response = client.post("/api/project/python", json={"enabled": enabled})
        assert response.status_code == 409 and "simulated Python" in response.json()["detail"]
        assert not service.updating
        assert ProjectSettings(tmp_path).python_environment is None
        assert service.open().agent.tools.settings.python_environment is None


async def test_python_creation_serializes_mutations_and_cancellation_clears_guard(
    tmp_path, monkeypatch, python_backend
):
    service, _ = setup(tmp_path)
    session = service.open()
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked_enable(root):
        assert root == tmp_path
        entered.set()
        await release.wait()
        return await python_backend.enable(root)

    monkeypatch.setattr("smok.python_runtime.enable", blocked_enable)
    changing = asyncio.create_task(service.update_python_environment(True))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert service.updating
        with pytest.raises(ValueError, match="settings update"):
            service.open()
        with pytest.raises(ValueError, match="settings update"):
            session.start("reload", {})
        queued = asyncio.create_task(service.update_python_environment(False))
        await asyncio.sleep(0)
        assert not queued.done() and not python_backend.calls
        changing.cancel()
        await asyncio.sleep(0)
        assert not changing.done() and service.updating
        changing.cancel()
        await asyncio.sleep(0)
        assert not changing.done() and service.updating
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await changing
        result = await asyncio.wait_for(queued, 2)
        assert not result["selected"] and not service.updating
        assert session.agent.tools.settings.python_environment is None
        assert [name for name, _ in python_backend.calls] == [
            "enable",
            "status",
            "disable",
            "status",
        ]
    finally:
        release.set()
        changing.cancel()
        await asyncio.gather(changing, return_exceptions=True)
        await service.close()


async def test_cancelled_threaded_selection_finishes_before_next_update(
    tmp_path, monkeypatch, python_backend
):
    service, _ = setup(tmp_path)
    session = service.open()
    await service.update_python_environment(True)
    python_backend.calls.clear()
    entered, release = threading.Event(), threading.Event()

    def blocked_disable(root):
        entered.set()
        assert release.wait(5), "Test did not release its fake settings writer."
        return python_backend.disable(root)

    async def next_enable(root):
        # The cancelled operation must finish the disk write and live refresh first.
        assert session.agent.tools.settings.python_environment is None
        assert ProjectSettings(root).python_environment is None
        return await python_backend.enable(root)

    monkeypatch.setattr("smok.python_runtime.disable", blocked_disable)
    monkeypatch.setattr("smok.python_runtime.enable", next_enable)
    changing = asyncio.create_task(service.update_python_environment(False))
    queued = None
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        changing.cancel()
        await asyncio.sleep(0)
        assert not changing.done() and service.updating
        queued = asyncio.create_task(service.update_python_environment(True))
        await asyncio.sleep(0)
        assert not queued.done() and not python_backend.calls
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await changing
        result = await asyncio.wait_for(queued, 2)
        assert result["selected"] and not service.updating
        assert session.agent.tools.settings.python_environment == ".venv"
        assert ProjectSettings(tmp_path).python_environment == ".venv"
        assert [name for name, _ in python_backend.calls] == [
            "disable",
            "status",
            "enable",
            "status",
        ]
    finally:
        release.set()
        await asyncio.gather(changing, *([queued] if queued else []), return_exceptions=True)
        await service.close()
