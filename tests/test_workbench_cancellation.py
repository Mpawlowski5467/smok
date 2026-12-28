"""Cancellation before first coroutine entry and failed saves stay durable."""

import json

from test_workbench_service import Model

from smok.gui.service import Service
from smok.gui.workbench import Runtime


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


async def test_stopping_the_session_before_its_run_starts_still_finishes_the_run(tmp_path):
    service, runtime, session = setup(tmp_path)

    async def action():
        raise AssertionError("A cancelled run must not start")

    run = runtime.begin(session, "consultation")
    runtime.launch(session, run, action)
    await session.stop()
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
