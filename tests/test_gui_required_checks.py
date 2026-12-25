"""Required checks in an owned session, Workbench continuation and saved receipts."""

import json

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_loop import DONE, STOP, call

from smok.evidence import command_evidence, file_signature
from smok.gui.verification import (
    VerificationRecorder,
    load_report,
    refresh_attribution,
    save_report,
)
from smok.types import Event

CHECK = "grep -q good source"


class CheckModel(Model):
    async def stream(self, system, messages, tools):
        events = [call("run_shell", {"command": CHECK}), STOP] if self.calls % 2 == 0 else DONE
        self.calls += 1
        for event in events:
            yield event


def request(client, path, checks):
    return client.post(
        path + "/actions",
        json={
            "action": "prompt",
            "data": {"prompt": "Check the source", "required_checks": checks},
        },
    )


def test_rejected_check_preserves_session_and_starts_no_work(tmp_path):
    service, app = setup(tmp_path, factory=CheckModel)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        session = client.post("/api/sessions", json={}).json()
        path = "/api/sessions/" + session["id"]
        for invalid in [None, "true", [False], ["a\nb"], ["true", "true"]]:
            assert request(client, path, invalid).status_code == 409
        assert client.patch(path, json={"mode": "plan"}).status_code == 200
        assert request(client, path, ["true"]).status_code == 409
        assert not service.workbench.snapshot()["tasks"]
        assert not service.owned(session["id"]).agent.model.calls
        assert not client.get(path).json()["state"]["messages"]


def test_unmet_checks_block_dependencies_and_follow_the_same_task_only(tmp_path):
    (tmp_path / "source").write_text("bad")
    service, app = setup(tmp_path, factory=CheckModel)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = "/api/sessions/" + identifier
        client.patch(path, json={"permissions": "full-auto"})
        assert request(client, path, [CHECK]).status_code == 202
        view = wait_for(client, identifier, lambda v: not v["busy"])
        assert view["verification"]["completion"] == "checks_unmet"
        task = client.get("/api/workbench").json()["tasks"][0]
        assert task["status"] == "needs_review"
        assert task["required_checks"] == [CHECK]
        assert task["receipt"]["required_checks"] == [{"command": CHECK, "status": "failed"}]
        dependent = service.workbench.mutate(
            "create_task", {"title": "Deploy", "dependencies": [task["id"]]}
        )["tasks"][-1]
        with pytest.raises(ValueError, match="dependencies first"):
            service.workbench.start(identifier, "prompt", {"task_id": dependent["id"]})

        def resume():
            return client.post(
                "/api/workbench/continue",
                json={
                    "session_id": identifier,
                    "task_id": task["id"],
                    "engine": "smok",
                    "prompt": "Continue",
                },
            )

        client.patch(path, json={"mode": "plan"})
        assert resume().status_code == 409
        client.patch(path, json={"mode": "build"})
        (tmp_path / "source").write_text("good")
        assert resume().status_code == 202
        view = wait_for(client, identifier, lambda v: not v["busy"])
        assert view["verification"]["completion"] == "complete"
        task = client.get("/api/workbench").json()["tasks"][0]
        assert task["status"] == "verified"
        assert task["receipt"]["required_checks"] == [{"command": CHECK, "status": "passed"}]
        assert not task["receipt"]["final_bytes_verified"]
        assert len(task["attempts"]) == 2

    restarted, app = setup(tmp_path, factory=CheckModel)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        verification = path + "/verification"
        assert client.get(verification).json()["required_checks"][0]["status"] == "passed"
        (tmp_path / "source").write_text("changed outside Smok")
        assert client.get(verification).json()["required_checks"][0]["status"] == "stale"
        task = client.get("/api/workbench").json()["tasks"][0]
        assert task["status"] == "needs_review" and task["verification_stale"]
        with pytest.raises(ValueError, match="verification is stale"):
            restarted.workbench.start(identifier, "prompt", {"task_id": dependent["id"]})
        (tmp_path / "source").write_text("good")
        assert client.get(verification).json()["required_checks"][0]["status"] == "passed"
        assert restarted.workbench.start(identifier, "prompt", {"task_id": dependent["id"]})
        restarted.workbench.finish(dependent["id"], {"completion": "cancelled"})


async def test_other_session_background_job_blocks_same_project_pass(tmp_path):
    (tmp_path / "source").write_text("good")
    service, _ = setup(tmp_path, factory=CheckModel)
    owner = service.open()
    session = service.open()
    session.agent.policy.mode = "full-auto"
    session.agent.max_iterations = 2
    try:
        session.start("prompt", {"prompt": "Check first", "required_checks": [CHECK]})
        await session.task
        task = service.workbench.snapshot()["tasks"][0]
        assert task["status"] == "verified"
        dependent = service.workbench.mutate(
            "create_task", {"title": "Deploy", "dependencies": [task["id"]]}
        )["tasks"][-1]
        job = json.loads(await owner.agent.tools.jobs.start("sleep 10"))
        with pytest.raises(ValueError, match="verification is stale"):
            service.workbench.start(session.id, "prompt", {"task_id": dependent["id"]})
        session.start("prompt", {"prompt": "Check", "required_checks": [CHECK]})
        await session.task
        assert session.verification["completion"] == "checks_unmet"
        assert session.verification["required_checks"][0]["status"] == "background_running"
        await owner.agent.tools.jobs.stop(job["id"])
        assert service.verification(session.id)["required_checks"][0]["status"] != "passed"
    finally:
        await service.close()


def test_bounded_report_keeps_required_evidence_and_fails_closed_on_corruption(tmp_path):
    identifier = "20261129T120000Z-12345678"
    recorder = VerificationRecorder(tmp_path, "prompt")
    recorder.observe(Event("required_checks", {"checks": [{"command": CHECK, "status": "passed"}]}))
    signature = file_signature(tmp_path)
    row = {"command": CHECK, "ok": True, "file_evidence": command_evidence(signature, signature)}
    receipt = recorder.finish([row] + [{"command": "later", "ok": True}] * 55, "complete")
    assert len(receipt["checks"]) == 50 and receipt["checks"][0]["command"] == CHECK
    assert receipt["required_checks"][0]["status"] == "passed"
    for overrides in [{"workspace": "/other"}, {"source": "worker"}, {"ok": False}]:
        altered = {**receipt, "checks": [{**receipt["checks"][0], **overrides}]}
        assert refresh_attribution(tmp_path, altered)["required_checks"][0]["status"] != "passed"
    receipt["required_checks"][0]["status"] = ["passed"]
    save_report(tmp_path, identifier, receipt)
    assert "invalid" in load_report(tmp_path, identifier)["detail"]


async def test_explicit_continuation_can_resolve_an_interrupted_required_command(tmp_path):
    (tmp_path / "source").write_text("good")
    service, _ = setup(tmp_path, factory=CheckModel)
    session = service.open()
    original = service.workbench.start(
        session.id, "prompt", {"prompt": "Inspect", "required_checks": [CHECK]}
    )
    service.workbench.observe(original, call("run_shell", {"command": CHECK}))
    service.workbench.finish(original, {"completion": "cancelled"})
    session.agent.policy.mode = "full-auto"
    session.start("prompt", {"task_id": original, "prompt": "Continue", "required_checks": [CHECK]})
    await session.task
    task = service.workbench.snapshot()["tasks"][0]
    assert task["status"] == "verified"
    assert task["activity"][0]["status"] == "needs_review"
    assert task["activity"][-1]["status"] == "completed"
    await service.close()
