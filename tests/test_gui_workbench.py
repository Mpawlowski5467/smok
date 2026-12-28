"""Workbench API ownership, permissions, recovery and exact consultation payloads."""

import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_gui_connections import NativeFixture

from smok.gui.workbench import Runtime
from smok.state import state_path, write_json
from smok.types import Event, Text


def wait_run(client, identifier, condition=lambda r: r["status"] not in {"running", "starting"}):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        response = client.get(f"/api/workbench/runs/{identifier}")
        assert response.status_code == 200, response.text
        value = response.json()
        if condition(value):
            return value
        time.sleep(0.01)
    pytest.fail("Workbench run did not reach expected state")


@pytest.fixture
def workbench(tmp_path):
    (tmp_path / "value.txt").write_text("good\n")
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        assert client.get("/api/workbench").status_code == 401
        login(client)
        session = client.post("/api/sessions", json={}).json()
        yield service, client, session["id"]


def test_revision_conflicts_and_graph_dependency_continuation(workbench):
    service, client, session = workbench
    first = client.get("/api/workbench").json()
    created = client.post(
        "/api/workbench",
        json={
            "operation": "create_task",
            "data": {"title": "Review architecture"},
            "revision": first["revision"],
        },
    )
    assert created.status_code == 200, created.text
    task = created.json()["tasks"][0]
    stale = client.post(
        "/api/workbench",
        json={
            "operation": "set_scope",
            "data": {"level": "redesign", "constraints": []},
            "revision": first["revision"],
        },
    )
    assert stale.status_code == 409
    response = client.post(
        "/api/workbench/continue",
        json={
            "session_id": session,
            "task_id": task["id"],
            "engine": "smok",
            "prompt": "Inspect this project",
        },
    )
    assert response.status_code == 202, response.text
    wait_for(client, session, lambda r: not r["busy"])
    tasks = client.get("/api/workbench").json()["tasks"]
    assert len(tasks) == 1 and tasks[0]["status"] == "completed"
    assert tasks[0]["session_id"] == session
    messages = service.owned(session).agent.messages
    text = "\n".join(
        block.text
        for m in messages
        if m.role == "user"
        for block in m.content
        if isinstance(block, Text)
    )
    assert "Never replay an interrupted command blindly" in text
    assert "Remaining work:" in text and task["id"] in text
    assert service.owned(session).verification["task_id"] == task["id"]


def test_lab_asks_with_session_permissions_and_cancel_releases_owner(workbench):
    service, client, session = workbench
    service.owned(session).agent.tools.settings.data["permissions"] = "full-auto"
    started = client.post(
        "/api/workbench/run",
        json={"session_id": session, "kind": "promise", "data": {"command": "cat value.txt"}},
    )
    assert started.status_code == 202, started.text
    identifier = started.json()["id"]
    pending = wait_run(client, identifier, lambda row: bool(row["pending"]))
    assert pending["pending"][0]["name"] == "run_shell"
    assert pending["pending"][0]["workspace"] != str(service.root)
    overlap = client.post(
        "/api/sessions/" + session + "/actions",
        json={"action": "prompt", "data": {"prompt": "overlap"}},
    )
    assert overlap.status_code == 409
    cancelled = client.post(f"/api/workbench/runs/{identifier}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert not service.owned(session).pending and not service.owned(session).busy
    assert (service.root / "value.txt").read_text() == "good\n"


def test_promise_result_survives_restart_and_becomes_stale(workbench):
    service, client, session = workbench
    snapshot = service.workbench.mutate(
        "add_promise", {"title": "value stays good", "check": "cat value.txt", "approved": True}
    )
    promise = snapshot["promises"][0]
    started = client.post(
        "/api/workbench/run",
        json={
            "session_id": session,
            "kind": "promise",
            "data": {"promise_id": promise["id"], "command": promise["check"]},
        },
    ).json()
    pending = wait_run(client, started["id"], lambda row: bool(row["pending"]))
    decision = client.post(
        f"/api/sessions/{session}/approvals",
        json={"request_id": pending["pending"][0]["request_id"], "decision": "allow"},
    )
    assert decision.status_code == 200, decision.text
    result = wait_run(client, started["id"])
    assert result["status"] == "verified" and result["result"]["status"] == "passed"
    current = client.get("/api/workbench").json()
    # The list of tasks calls it what the app calls it.
    assert [task["title"] for task in current["tasks"]] == ["Try out a check"]
    assert current["promises"][0]["stale"] is False
    assert current["tasks"][-1]["status"] == "verified"
    dependency = service.workbench.mutate(
        "create_task", {"title": "Dependent task", "dependencies": [result["task_id"]]}
    )["tasks"][-1]
    (service.root / "value.txt").write_text("changed\n")
    stale = client.get("/api/workbench").json()
    assert stale["promises"][0]["stale"] is True
    assert stale["runs"][0]["status"] == "needs_review"
    assert stale["tasks"][0]["status"] == "needs_review"
    with pytest.raises(ValueError, match="verification is stale"):
        service.workbench.start(session, "prompt", {"task_id": dependency["id"]})
    assert service.workbench.start(session, "prompt", {"task_id": result["task_id"]})
    service.workbench.finish(result["task_id"], {"completion": "cancelled"})
    restored = Runtime(service, ORIGIN)
    assert restored.view(started["id"])["result"] == result["result"]
    assert not restored.view(started["id"])["owned"]


class Consultation:
    calls = []
    request_tool = False

    def __init__(self, config):
        self.config = config

    async def stream(self, system, messages, tools):
        self.calls.append((system, messages, tools))
        if self.request_tool:
            yield Event(
                "tool_call", {"name": "run_shell", "arguments": '{"command":"touch leaked"}'}
            )
        else:
            yield Event("text_delta", {"text": "Try a bounded experiment."})
        yield Event("usage", {"input_tokens": 10, "output_tokens": 8})
        yield Event("stop", {"reason": "stop"})


def test_consultation_sends_only_exact_reviewed_payload_and_never_tools(workbench):
    service, client, session = workbench
    service.factory = Consultation
    Consultation.calls = []
    Consultation.request_tool = False
    (service.root / "private.txt").write_text("PRIVATE_WORKSPACE_CONTENT")
    packet = client.post(
        "/api/workbench/handoff",
        json={
            "session_id": session,
            "purpose": "consultation",
            "example": "Two synthetic rows",
            "paths": [],
        },
    )
    assert packet.status_code == 200, packet.text
    assert not Consultation.calls
    assert "PRIVATE_WORKSPACE_CONTENT" not in packet.text
    prompt = "Reviewed synthetic example only"
    body = {
        "session_id": session,
        "engine": "consultation",
        "model": "local/gui-test",
        "prompt": prompt,
        "packet_digest": hashlib.sha256(prompt.encode()).hexdigest(),
    }
    wrong = client.post("/api/workbench/continue", json={**body, "prompt": prompt + " changed"})
    assert wrong.status_code == 409 and not Consultation.calls
    response = client.post("/api/workbench/continue", json=body)
    assert response.status_code == 202, response.text
    result = wait_run(client, response.json()["id"])
    assert result["status"] == "completed" and result["result"]["tools_executed"] == 0
    system, messages, tools = Consultation.calls[0]
    assert len(messages) == 1 and messages[0].content[0].text == prompt and tools == []
    assert "PRIVATE_WORKSPACE_CONTENT" not in system
    assert service.workbench.snapshot()["tasks"][0]["title"] == "Get a second opinion"
    Consultation.request_tool = True
    response = client.post("/api/workbench/continue", json=body)
    result = wait_run(client, response.json()["id"])
    assert result["status"] == "failed" and "No tool was executed" in result["error"]
    assert not (service.root / "leaked").exists()


def test_native_handoff_retains_task_and_approval_control(workbench):
    service, client, session = workbench
    native = service.connections = NativeFixture()
    task = service.workbench.mutate("create_task", {"title": "Continue review"})["tasks"][0]
    service.workbench.mutate("create_task", {"title": "Unrelated private task"})
    packet = client.post(
        "/api/workbench/handoff",
        json={
            "session_id": session,
            "task_id": task["id"],
            "paths": [],
        },
    )
    assert packet.status_code == 200, packet.text
    assert "Continue review" in packet.json()["text"]
    assert "Unrelated private task" not in packet.json()["text"]
    response = client.post(
        "/api/workbench/continue",
        json={
            "session_id": session,
            "task_id": task["id"],
            "engine": "codex",
            "model": "native-test",
            "prompt": "Reviewed continuation",
        },
    )
    assert response.status_code == 202, response.text
    run = response.json()
    assert run["task_id"] == task["id"] and run["native_id"] == "1"
    assert run["pending"][0]["id"] == "approval"
    assert native.calls[0][1] == "Reviewed continuation"
    cancelled = client.post(f"/api/workbench/runs/{run['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled" and not native.busy
    assert service.workbench.snapshot()["tasks"][0]["status"] == "cancelled"


def test_persisted_interruption_is_reviewable_without_replay(workbench):
    service, client, session = workbench
    runtime = service.workbench_runtime
    run = runtime.begin(service.owned(session), "failure")
    observer = Runtime(service, ORIGIN)
    assert observer.view(run["id"])["status"] == "running"
    service.workbench.close()
    service.workbench.recover()
    assert observer.view(run["id"])["status"] == "interrupted"
    recovered = Runtime(service, ORIGIN)
    assert recovered.view(run["id"])["status"] == "interrupted"
    raw = json.loads(state_path(service.root, "workbench", "runs", run["id"] + ".json").read_text())
    assert raw["status"] == "interrupted"
    assert not recovered.tasks


def test_experiments_respect_plan_and_registered_consumers(workbench):
    service, client, session = workbench
    service.owned(session).agent.set_mode("plan")
    body = {"session_id": session, "kind": "promise", "data": {"command": "cat value.txt"}}
    assert client.post("/api/workbench/run", json=body).status_code == 409
    native = client.post(
        "/api/workbench/continue",
        json={
            "session_id": session,
            "engine": "codex",
            "model": "native-test",
            "prompt": "Do work",
            "permission": "workspace-write",
        },
    )
    assert native.status_code == 409
    service.owned(session).agent.set_mode("build")
    body.update(
        kind="consumers",
        data={"consumers": [{"id": "unknown", "name": "project", "path": ".", "check": "true"}]},
    )
    assert client.post("/api/workbench/run", json=body).status_code == 409
    body.update(kind="browser", data={"url": ORIGIN})
    assert client.post("/api/workbench/run", json=body).status_code == 409
    assert not service.workbench_runtime.runs


def test_native_start_failure_does_not_leave_running_receipt(workbench):
    service, client, session = workbench

    class FailedNative(NativeFixture):
        async def start(self, *args, **kwargs):
            raise ValueError("Native fixture could not start")

    service.connections = FailedNative()
    response = client.post(
        "/api/workbench/continue",
        json={"session_id": session, "engine": "codex", "model": "native-test", "prompt": "Review"},
    )
    assert response.status_code == 409
    assert service.owned(session).verification["completion"] == "error"
    assert service.workbench.snapshot()["tasks"][0]["status"] == "failed"


def test_second_opinion_comes_from_the_chosen_model_only_this_time(tmp_path):
    asked = []

    class Recorded(Model):
        async def stream(self, system, messages, tools):
            asked.append(self.name)
            async for event in super().stream(system, messages, tools):
                yield event

    service, app = setup(tmp_path, Recorded)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        client.patch(f"/api/sessions/{identifier}", json={"permissions": "full-auto"})

        def ask(**data):
            response = client.post(
                f"/api/sessions/{identifier}/actions",
                json={"action": "oracle", "data": {"question": "Is it safe?", **data}},
            )
            assert response.status_code == 202, response.text
            view = wait_for(client, identifier, lambda v: not v["busy"])
            return view["events"]

        results = [e["data"] for e in ask(model="local/other") if e["type"] == "action_result"]
        answer = json.loads(results[-1]["content"])
        assert (answer["model"], answer["summary"]) == ("local/other", "The workspace is ready.")
        assert asked == ["local/other"]
        # The choice is not kept, and a name that is not a model says so before anything is sent.
        assert session.team.chosen == {}
        errors = [e["data"]["message"] for e in ask(model="nowhere") if e["type"] == "error"]
        assert errors and asked == ["local/other"]
        assert session.team.chosen == {}
        assert session.team.routed("oracle").name == "local/gui-test"


def test_messages_and_second_opinions_go_on_past_the_helper_request_limit(tmp_path):
    class Answers(Model):
        async def stream(self, system, messages, tools):
            yield Event("text_delta", {"text": "The workspace is ready."})
            yield Event("usage", {"input_tokens": 40, "output_tokens": 8})
            yield Event("stop", {"reason": "stop"})

    write_json(state_path(tmp_path, "settings.json"), {"team": {"max_requests": 1}})
    service, app = setup(tmp_path, Answers)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        client.patch(f"/api/sessions/{identifier}", json={"permissions": "full-auto"})
        session = service.sessions[identifier]
        assert session.team.config.max_requests == 1

        def act(action, **data):
            response = client.post(
                f"/api/sessions/{identifier}/actions", json={"action": action, "data": data}
            )
            assert response.status_code == 202, response.text
            return wait_for(client, identifier, lambda v: not v["busy"])["events"]

        for index in range(3):
            events = act("prompt", prompt=f"Message {index}")
            assert [e for e in events if e["type"] == "turn_finished"][-1]["data"]["reason"] == (
                "complete"
            )
            assert not any(e["type"] == "budget_exhausted" for e in events)
        # Asked by the user, each second opinion is a turn of its own.
        for _ in range(2):
            events = act("oracle", question="Is it safe?")
            answer = json.loads(
                [e["data"] for e in events if e["type"] == "action_result"][-1]["content"]
            )
            assert answer["reason"] == "complete" and answer["errors"] == []
        assert session.agent.budget.requests == 5


def test_a_refused_continuation_leaves_the_chat_on_its_model(workbench, monkeypatch):
    service, client, identifier = workbench
    session = service.sessions[identifier]
    before = session.agent.model, session.team.primary, session.team.active_config

    def refuse(*_args):
        assert session.agent.model is not before[0]
        raise ValueError("Enable vision on the selected model profile.")

    monkeypatch.setattr(session, "start", refuse)
    body = {"session_id": identifier, "engine": "smok", "model": "local/gui-test", "prompt": "Go"}
    response = client.post("/api/workbench/continue", json=body)
    assert response.status_code == 409 and "Enable vision" in response.json()["detail"]
    after = session.agent.model, session.team.primary, session.team.active_config
    assert all(old is new for old, new in zip(before, after, strict=True))
