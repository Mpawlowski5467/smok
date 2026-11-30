import pytest

from smok.gui.service import Service
from smok.types import Event, Text
from smok.workbench import Workbench


class Model:
    def __init__(self, config):
        self.config = config
        self.name = config.name
        self.systems = []

    async def stream(self, system, messages, tools):
        self.systems.append(system)
        yield Event("text_delta", {"text": "Done"})
        yield Event("stop", {"reason": "stop"})


async def test_service_tracks_ordinary_actions_and_refreshes_workbench_context(tmp_path):
    service = Service(tmp_path, model="local/gui-test", factory=Model)
    session = service.open()
    service.workbench.mutate("set_scope", {"level": "cleanup", "constraints": ["Preserve API"]})
    decision = service.workbench.mutate(
        "add_decision",
        {
            "title": "Sort order",
            "options": ["Ascending", "Descending"],
        },
    )["decisions"][0]
    session.start("prompt", {"prompt": "Inspect this project"})
    await session.task
    assert "Preserve API" in session.agent.model.systems[0]
    assert "UNRESOLVED" in session.agent.model.systems[0]
    task = service.workbench.snapshot()["tasks"][0]
    assert task["status"] == "completed" and task["session_id"] == session.id
    service.workbench.mutate("resolve_decision", {"id": decision["id"], "resolution": "Descending"})
    assert "=> Descending" in session.agent.base_system()
    assert "UNRESOLVED" not in session.agent.base_system()
    # Guidance is refreshed in the system context, without modifying the user's saved text.
    assert any(
        isinstance(block, Text) and block.text == "Inspect this project"
        for message in session.agent.messages
        for block in message.content
    )
    await service.close()


async def test_service_runs_selected_task_and_recovers_only_stale_owners(tmp_path):
    stale = Workbench(tmp_path)
    task_id = stale.start("old-session", "prompt", {"prompt": "Interrupted work"})
    service = Service(tmp_path, model="local/gui-test", factory=Model)
    assert service.workbench.snapshot()["tasks"][0]["status"] == "running"
    await service.close()
    stale.close()
    restarted = Service(tmp_path, model="local/gui-test", factory=Model)
    assert restarted.workbench.snapshot()["tasks"][0]["status"] == "needs_review"
    session = restarted.open()
    session.start(
        "prompt", {"prompt": restarted.workbench.continuation(task_id), "task_id": task_id}
    )
    await session.task
    assert len(restarted.workbench.snapshot()["tasks"]) == 1
    assert restarted.workbench.snapshot()["tasks"][0]["status"] == "completed"
    with pytest.raises(ValueError, match="completed"):
        session.start("prompt", {"prompt": "Again", "task_id": task_id})
    await restarted.close()


async def test_immediate_stop_closes_task_that_never_entered_its_coroutine(tmp_path):
    service = Service(tmp_path, model="local/gui-test", factory=Model)
    session = service.open()
    session.start("prompt", {"prompt": "Do not execute"})
    await session.stop()
    assert session.agent.model.systems == []
    assert not session.busy
    assert service.workbench.snapshot()["tasks"][0]["status"] == "cancelled"
    assert session.verification["completion"] == "cancelled"
    await service.close()
