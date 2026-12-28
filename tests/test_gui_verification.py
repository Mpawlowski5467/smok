import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_loop import DONE, STOP, call
from test_phase5_lab import repository
from test_phase5_team import model
from test_phase5_team import setup as team_setup

from smok.checkpoints import Checkpoints
from smok.gui.server import create_app
from smok.gui.service import Service
from smok.gui.verification import VerificationRecorder, load_notes, load_report, save_notes
from smok.state import state_path
from smok.types import Event


def test_acceptance_notes_survive_restart_and_port_and_reject_stale_updates(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}/acceptance"
        assert client.get(path).json() == {
            "items": [],
            "remaining": "",
            "revision": 0,
            "stored": False,
        }
        notes = {"items": [{"text": "Review the diff", "done": True}], "remaining": "Test launch"}
        saved = client.put(path, json={**notes, "revision": 0})
        assert saved.status_code == 200 and saved.json()["revision"] == 1
        stale = client.put(path, json={"items": [], "remaining": "Overwrite", "revision": 0})
        assert stale.status_code == 409 and "another window" in stale.json()["detail"]
        assert client.get(path).json() == {**notes, "revision": 1, "stored": True}
        assert client.delete(f"/api/sessions/{identifier}").status_code == 200
        # User assessments can be saved for watch-only sessions, without taking writer ownership.
        assert client.put(path, json={**notes, "revision": 1}).status_code == 200

    new_origin = "http://127.0.0.1:9876"
    restarted = Service(tmp_path, model="local/gui-test", factory=Model)
    app = create_app(tmp_path, service=restarted, token="launch-secret", origin=new_origin)
    with TestClient(app, base_url=new_origin, headers={"origin": new_origin}) as client:
        login(client)
        assert client.get(path).json() == {**notes, "revision": 2, "stored": True}
        second = client.post("/api/sessions", json={}).json()["id"]
        assert client.get(f"/api/sessions/{second}/acceptance").json()["items"] == []


def test_acceptance_notes_validation_symlinks_and_write_failure_preserve_data(
    tmp_path, monkeypatch
):
    import smok.gui.verification as module

    identifier = "20261129T120000Z-12345678"
    notes = {"items": [{"text": "A", "done": False}], "remaining": "Keep me"}
    save_notes(tmp_path, identifier, notes, 0)
    for invalid in (
        {"items": [{"text": "A", "done": "false"}], "remaining": ""},
        {"items": [{"text": " " * 1001 + "A", "done": False}], "remaining": ""},
        {"items": [], "remaining": "x" * 20001},
    ):
        with pytest.raises(ValueError):
            save_notes(tmp_path, identifier, invalid, 1)
    original = load_notes(tmp_path, identifier)

    def fail(*args):
        raise OSError("private disk exception")

    monkeypatch.setattr(module, "write_json", fail)
    with pytest.raises(ValueError, match="could not be saved") as error:
        save_notes(tmp_path, identifier, {"items": [], "remaining": "lost"}, 1)
    assert "private disk" not in str(error.value)
    assert load_notes(tmp_path, identifier) == original
    path = state_path(tmp_path, "gui", "acceptance", identifier + ".json")
    path.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text("untouched")
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        load_notes(tmp_path, identifier)
    assert outside.read_text() == "untouched"


class ShellModel(Model):
    async def stream(self, system, messages, tools):
        if self.calls == 0:
            yield Event(
                "tool_call",
                {
                    "id": "shell",
                    "name": "run_shell",
                    "arguments": json.dumps(
                        {
                            "command": "printf 'after\\n' > hello.py; "
                            "printf 'created\\n' > new.txt",
                        }
                    ),
                },
            )
            reason = "tool_calls"
        else:
            yield Event("text_delta", {"text": "Done"})
            reason = "stop"
        self.calls += 1
        yield Event("stop", {"reason": reason})


def test_shell_checkpoint_receipt_survives_restart_without_claiming_final_byte_proof(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    service, app = setup(tmp_path, factory=ShellModel)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.patch(path, json={"permissions": "full-auto"})
        client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": "make files"}})
        wait_for(client, identifier, lambda view: not view["busy"])
        receipt = client.get(path + "/verification").json()
        assert receipt["changed_files"] == ["hello.py", "new.txt"]
        assert "+after" in receipt["diff"] and "+created" in receipt["diff"]
        assert len(receipt["checks"]) == 1
        assert receipt["checks"][0]["workspace"] == str(tmp_path)
        assert receipt["checks"][0]["source"] == "shell"
        assert receipt["completion"] == "complete" and receipt["final_bytes_verified"] is False
    # Later user edits cannot silently update the historical receipt or acquire its check results.
    (tmp_path / "hello.py").write_text("later edit\n")
    restarted, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert client.get(path + "/verification").json() == receipt
        client.post("/api/sessions", json={"resume": identifier})
        assert client.get(path + "/verification").json() == receipt


def test_checkpoint_receipt_covers_multiple_boundaries_binary_deletion_mode_and_undo(tmp_path):
    file = tmp_path / "shell.txt"
    file.write_text("old\n")
    deleted = tmp_path / "deleted.txt"
    deleted.write_text("gone\n")
    checkpoints = Checkpoints(tmp_path)
    recorder = VerificationRecorder(tmp_path, "prompt")
    checkpoints.begin()
    file.write_text("new\n")
    file.chmod(0o755)
    deleted.unlink()
    (tmp_path / "binary.bin").write_bytes(b"\0\1")
    checkpoints.finish()
    checkpoints.begin()
    (tmp_path / "worker-applied.txt").write_text("worker patch\n")
    checkpoints.finish()
    receipt = recorder.finish([], "complete", background_running=True)
    assert receipt["checkpoints"] == [1, 2]
    assert receipt["changed_files"] == [
        "binary.bin",
        "deleted.txt",
        "shell.txt",
        "worker-applied.txt",
    ]
    assert "Binary file changed: binary.bin" in receipt["diff"]
    assert "File type or permissions changed: shell.txt" in receipt["diff"]
    assert "Background commands are still running" in receipt["detail"]
    undo = VerificationRecorder(tmp_path, "undo")
    checkpoints.undo()
    receipt = undo.finish([], "action_finished")
    assert receipt["changed_files"] == ["worker-applied.txt"]
    assert "-worker patch" in receipt["diff"]


async def test_worker_shell_changes_and_checks_remain_attributed_to_isolated_workspace(tmp_path):
    repository(tmp_path)
    command = "printf 'worker shell\\n' > 'new file.txt'"
    child = model(turns=[[call("run_shell", {"command": command}), STOP], DONE, DONE])
    agent, team = team_setup(tmp_path, full_auto=True, factory=lambda config: child)
    recorder = VerificationRecorder(tmp_path, "delegate")
    team.emit = recorder.observe
    result = json.loads(
        await team.execute(
            "delegate",
            {"tasks": [{"task": "write through shell", "role": "edit"}]},
        )
    )
    report = recorder.finish([], "action_finished")
    assert report["changed_files"] == [] and report["checkpoint"] is None
    worker = report["workers"][0]
    assert worker["complete"] and worker["changed_files"] == ["new file.txt"]
    assert "+worker shell" in worker["diff"]
    assert not (tmp_path / "new file.txt").exists()
    assert Path(result["workers"][0]["workspace"]) != tmp_path
    assert report["checks"] == [
        {
            "command": command,
            "ok": True,
            "output": "Exit code: 0\n",
            "workspace": worker["workspace"],
            "source": "worker",
            "attribution": "Ran in this folder while Smok worked on your message.",
        }
    ]
    await agent.tools.close()


async def test_corrupt_receipt_does_not_block_valid_session_resume(tmp_path):
    service, _ = setup(tmp_path)
    session = service.open()
    identifier = session.id
    await service.close()
    path = state_path(tmp_path, "gui", "verification", identifier + ".json")
    path.parent.mkdir(parents=True)
    path.write_text("not-json")
    restarted, _ = setup(tmp_path)
    resumed = restarted.open(resume=identifier)
    assert "missing or invalid" in resumed.verification["detail"]
    assert not resumed.verification["final_bytes_verified"]
    await restarted.close()
    assert path.read_text() == "not-json"


async def test_receipt_save_failure_cleans_up_and_leaves_honest_in_memory_result(
    tmp_path, monkeypatch
):
    import smok.gui.service as module

    service, _ = setup(tmp_path)
    session = service.open()
    original = module.save_report
    calls = 0

    def fail_final(root, identifier, report):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise OSError("private path failure")
        return original(root, identifier, report)

    monkeypatch.setattr(module, "save_report", fail_final)
    session.start("reload", {})
    task = session.task
    await asyncio.wait_for(task, 3)
    assert not session.busy and session.verification_recorder is None
    assert not session.verification["final_bytes_verified"]
    assert "could not be completed" in session.verification["detail"].lower()
    assert load_report(tmp_path, session.id)["completion"] != "action_finished"
    await service.close()
