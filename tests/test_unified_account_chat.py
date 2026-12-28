"""Account model selection retains Smok's session, tools, and Workbench workflows."""

import copy
import hashlib
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup, wait_for
from test_gui_workbench import wait_run

from smok.types import Event, Text, ToolResult


class ChatModel:
    """A provider-independent fixture: account selectors never invoke a real CLI."""

    def __init__(self, config):
        self.name = config.name
        self.config = replace(config, repo_map_tokens=0, max_output_tokens=128)
        self.requests = []
        self.stage = 0
        self.editing = False

    async def stream(self, system, messages, tools):
        self.requests.append((system, copy.deepcopy(messages), [tool.name for tool in tools]))
        latest = next(
            (
                block.text
                for message in reversed(messages)
                if message.role == "user"
                for block in message.content
                if type(block) is Text
            ),
            "",
        )
        if self.stage == 0 and "edit hello" in latest:
            self.editing = True
        calls = [
            ("read_file", {"path": "hello.py"}),
            ("edit_file", {"path": "hello.py", "old_text": "before", "new_text": "after"}),
            (
                "write_todos",
                {
                    "items": [
                        {"id": "verify", "text": "Check the shared change", "status": "pending"}
                    ]
                },
            ),
        ]
        if self.editing and self.stage < len(calls):
            name, arguments = calls[self.stage]
            yield Event(
                "tool_call",
                {"id": f"call-{self.stage}", "name": name, "arguments": json.dumps(arguments)},
            )
            reason = "tool_calls"
        else:
            yield Event("text_delta", {"text": f"Response from {self.name}."})
            reason = "stop"
        self.stage += 1
        yield Event("usage", {"input_tokens": 20, "output_tokens": 5})
        yield Event("stop", {"reason": reason})


@pytest.fixture
def chat(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    adapters = []

    def factory(config):
        adapter = ChatModel(config)
        adapters.append(adapter)
        return adapter

    service, app = setup(tmp_path, factory=factory)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        yield service, client, identifier, adapters


def prompt(client, identifier, text):
    response = client.post(
        f"/api/sessions/{identifier}/actions",
        json={"action": "prompt", "data": {"prompt": text}},
    )
    assert response.status_code == 202, response.text


def select(client, identifier, model):
    response = client.patch(f"/api/sessions/{identifier}", json={"model": model})
    assert response.status_code == 200, response.text
    assert response.json()["state"]["model"] == model
    return response.json()


def test_local_codex_claude_switches_preserve_shared_history_tools_and_checkpoints(chat):
    service, client, identifier, adapters = chat
    path = f"/api/sessions/{identifier}"
    assert (
        client.post(path + "/context", json={"action": "pin", "target": "hello.py"}).status_code
        == 200
    )
    prompt(client, identifier, "Remember the shared marker.")
    first = wait_for(client, identifier, lambda row: not row["busy"])
    original_messages = first["state"]["messages"]
    before = select(client, identifier, "native:codex:fixture-model")
    assert before["id"] == identifier and before["state"]["messages"] == original_messages
    prompt(client, identifier, "Please edit hello using the normal permission flow.")
    pending = wait_for(client, identifier, lambda row: bool(row["pending"]))
    assert "+after" in pending["pending"][0]["diff"]
    assert (service.root / "hello.py").read_text() == "before\n"
    assert client.patch(path, json={"model": "native:claude-code:sonnet"}).status_code == 409
    approved = client.post(
        path + "/approvals",
        json={"request_id": pending["pending"][0]["request_id"], "decision": "allow"},
    )
    assert approved.status_code == 200, approved.text
    edited = wait_for(client, identifier, lambda row: not row["busy"])
    assert (service.root / "hello.py").read_text() == "after\n"
    assert edited["state"]["todos"][0]["id"] == "verify"
    assert edited["checkpoints"] and edited["verification"]["changed_files"] == ["hello.py"]
    assert edited["state"]["pins"] == ["hello.py"]

    switched = select(client, identifier, "native:claude-code:sonnet")
    for field in ("messages", "pins", "todos", "last_checkpoint", "usage"):
        assert switched["state"][field] == edited["state"][field]
    assert switched["checkpoints"] == edited["checkpoints"]
    prompt(client, identifier, "Continue using the earlier marker and tool results.")
    continued = wait_for(client, identifier, lambda row: not row["busy"])
    claude = next(adapter for adapter in adapters if adapter.name == "native:claude-code:sonnet")
    _, messages, tools = claude.requests[0]
    assert "Remember the shared marker." in repr(messages)
    assert any(isinstance(block, ToolResult) for message in messages for block in message.content)
    assert "read_file" in tools and "edit_file" in tools
    assert continued["state"]["usage"]["requests"] > edited["state"]["usage"]["requests"]
    back = select(client, identifier, "local/gui-test")
    assert back["state"]["messages"] == continued["state"]["messages"]
    assert back["state"]["todos"] == continued["state"]["todos"]
    assert not service.connections.runs


@pytest.mark.parametrize("model", ["native:codex:fixture-model", "native:claude-code:sonnet"])
def test_account_model_and_transcript_survive_release_resume_and_settings_update(chat, model):
    service, client, identifier, _ = chat
    select(client, identifier, model)
    prompt(client, identifier, "Keep this conversation when the model is restored.")
    before = wait_for(client, identifier, lambda row: not row["busy"])
    saved = client.put("/api/settings", json={"permissions": "auto-edit"})
    assert saved.status_code == 200, saved.text
    assert service.owned(identifier).agent.config.name == model
    assert client.delete(f"/api/sessions/{identifier}").status_code == 200
    response = client.post("/api/sessions", json={"resume": identifier})
    assert response.status_code == 200, response.text
    resumed = response.json()
    assert resumed["id"] == identifier and resumed["owned"]
    assert resumed["state"]["model"] == resumed["state"]["primary_model"] == model
    assert resumed["state"]["messages"] == before["state"]["messages"]
    assert resumed["state"]["usage"] == before["state"]["usage"]
    assert resumed["permissions"] == "auto-edit"
    assert not service.connections.runs


def test_workbench_continuation_and_consultation_use_account_adapter_in_normal_flows(chat):
    service, client, identifier, adapters = chat
    service.workbench.mutate(
        "set_scope", {"level": "cleanup", "constraints": ["Preserve shared API"]}
    )
    service.workbench.mutate(
        "add_decision", {"title": "Keep sorting", "options": ["Ascending", "Descending"]}
    )
    task = service.workbench.mutate("create_task", {"title": "Continue the same work"})["tasks"][0]
    response = client.post(
        "/api/workbench/continue",
        json={
            "session_id": identifier,
            "task_id": task["id"],
            "engine": "smok",
            "model": "native:codex:fixture-model",
            "prompt": "Continue with the saved scope.",
        },
    )
    assert response.status_code == 202, response.text
    finished = wait_for(client, identifier, lambda row: not row["busy"])
    codex = next(adapter for adapter in adapters if adapter.name == "native:codex:fixture-model")
    system, messages, tools = codex.requests[0]
    assert "Preserve shared API" in system and "Keep sorting" in system
    assert "Remaining work:" in repr(messages) and task["id"] in repr(messages)
    assert tools and finished["verification"]["task_id"] == task["id"]
    assert service.workbench.snapshot()["tasks"][0]["status"] == "completed"
    transcript = finished["state"]["messages"]

    reviewed = "A synthetic example with no inherited private context."
    response = client.post(
        "/api/workbench/continue",
        json={
            "session_id": identifier,
            "engine": "consultation",
            "model": "native:claude-code:sonnet",
            "prompt": reviewed,
            "packet_digest": hashlib.sha256(reviewed.encode()).hexdigest(),
        },
    )
    assert response.status_code == 202, response.text
    result = wait_run(client, response.json()["id"])
    assert result["status"] == "completed" and result["result"]["tools_executed"] == 0
    claude = next(adapter for adapter in adapters if adapter.name == "native:claude-code:sonnet")
    system, messages, tools = claude.requests[0]
    assert len(messages) == 1 and messages[0].content == [Text(reviewed)]
    assert tools == [] and "Preserve shared API" not in system
    assert client.get(f"/api/sessions/{identifier}").json()["state"]["messages"] == transcript
    assert not service.connections.runs


def test_review_stays_in_the_account_chat_and_uses_smok_plan_mode(chat):
    service, client, identifier, adapters = chat
    model = "native:claude-code:sonnet"
    select(client, identifier, model)
    prompt(client, identifier, "Retain the earlier discussion for the review.")
    first = wait_for(client, identifier, lambda row: not row["busy"])
    response = client.post(
        f"/api/sessions/{identifier}/actions", json={"action": "review", "data": {}}
    )
    assert response.status_code == 202, response.text
    reviewed = wait_for(client, identifier, lambda row: not row["busy"])
    adapter = next(adapter for adapter in adapters if adapter.name == model)
    assert len(adapter.requests) >= 2
    assert "Retain the earlier discussion" in repr(adapter.requests[-1][1])
    assert reviewed["state"]["mode"] == "build" and reviewed["state"]["model"] == model
    assert len(reviewed["state"]["messages"]) > len(first["state"]["messages"])
    assert any(event["type"] == "turn_finished" for event in reviewed["events"])
    assert not service.connections.runs
