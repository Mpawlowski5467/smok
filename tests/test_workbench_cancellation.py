"""Cancellation before first coroutine entry and native cleanup failures stay durable."""

import asyncio
import json

from test_workbench_service import Model

from smok.gui.service import Service
from smok.gui.workbench import Runtime


class Native:
    busy = False

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def snapshot(self, identifier):
        return {"id": identifier, "status": "running", "approvals": []}

    async def cancel(self, identifier):
        self.calls.append(identifier)
        if self.fail:
            raise OSError("Native pipe lost")
        return {"status": "cancelled"}

    async def close(self):
        pass


def setup(root):
    service = Service(root, model="local/gui-test", factory=Model)
    runtime = service.workbench_runtime = Runtime(service, "http://127.0.0.1:8765")
    session = service.open()
    return service, runtime, session


async def test_cancel_before_drive_enters_does_not_execute_and_persists_completion(tmp_path):
    service, runtime, session = setup(tmp_path)
    entered = False

    async def action():
        nonlocal entered
        entered = True
        return {"status": "passed"}

    run = runtime.begin(session, "promise")
    runtime.launch(session, run, action)
    result = await runtime.cancel(run["id"])
    assert entered is False
    assert result["status"] == "cancelled" and not result["owned"]
    assert not session.busy and runtime.tasks == {}
    assert service.workbench.snapshot()["tasks"][0]["status"] == "cancelled"
    assert json.loads(runtime.path(run["id"]).read_text())["status"] == "cancelled"
    await runtime.close()
    await service.close()


async def test_native_cancellation_failure_marks_uncertain_state_and_releases_session(tmp_path):
    service, runtime, session = setup(tmp_path)
    service.connections = Native(fail=True)
    entered = asyncio.Event()

    async def action():
        entered.set()
        await asyncio.Future()

    run = runtime.begin(session, "handoff", native_id="native-run")
    runtime.launch(session, run, action)
    await entered.wait()
    result = await runtime.cancel(run["id"])
    assert result["status"] == "needs_review" and "may still be running" in result["error"]
    assert service.connections.calls == ["native-run"]
    assert not session.busy and runtime.tasks == {}
    assert service.workbench.snapshot()["tasks"][0]["status"] == "needs_review"
    assert json.loads(runtime.path(run["id"]).read_text())["status"] == "needs_review"
    await runtime.close()
    await service.close()


async def test_session_stop_uses_runtime_cleanup_even_before_native_monitor_starts(tmp_path):
    service, runtime, session = setup(tmp_path)
    service.connections = Native()

    async def action():
        raise AssertionError("A cancelled monitor must not start")

    run = runtime.begin(session, "handoff", native_id="already-started")
    runtime.launch(session, run, action)
    await session.stop()
    assert service.connections.calls == ["already-started"]
    assert runtime.view(run["id"])["status"] == "cancelled"
    assert not runtime.tasks and not session.busy
    await runtime.close()
    await service.close()


async def test_run_save_failure_still_finishes_core_task_and_releases_session(
    tmp_path, monkeypatch
):
    service, runtime, session = setup(tmp_path)

    async def action():
        return {"status": "passed"}

    run = runtime.begin(session, "promise")

    def fail_save(run):
        raise OSError("Disk unavailable")

    monkeypatch.setattr(runtime, "save", fail_save)
    runtime.launch(session, run, action)
    await session.task
    assert not session.busy and not runtime.tasks
    assert run["status"] == "needs_review" and "run evidence" in run["persistence_error"]
    assert service.workbench.snapshot()["tasks"][0]["status"] == "needs_review"
    assert session.verification["completion"] == "error"
    await runtime.close()
    await service.close()
