"""Notifications about requests that wait for the person's answer."""

import asyncio
import json
import re
import socket
import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup, wait_for

from smok.gui import attention
from smok.gui.projects import ProjectManager, ProjectRegistry, steady_port
from smok.permissions import Unanswered


@pytest.fixture
def client(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    _, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        yield client


def ask(client):
    """A task that waits for an answer, and the request."""
    identifier = client.post("/api/sessions", json={}).json()["id"]
    body = {"action": "prompt", "data": {"prompt": "edit hello"}}
    assert client.post(f"/api/sessions/{identifier}/actions", json=body).status_code == 202
    view = wait_for(client, identifier, lambda view: view["pending"])
    return identifier, view["pending"][0]


def next_waiting(stream):
    for _ in range(40):
        packet = stream.receive_json()
        if packet["type"] in {"snapshot", "waiting"}:
            return packet["data"]["requests"]
    pytest.fail("The page was not told what waits.")


def test_a_page_hears_about_requests_in_other_tasks(client, tmp_path):
    asking, request = ask(client)
    looked_at = client.post("/api/sessions", json={}).json()["id"]
    address = ORIGIN.replace("http:", "ws:") + f"/api/sessions/{looked_at}/events"
    with client.websocket_connect(address) as stream:
        (row,) = next_waiting(stream)
        assert row == {
            "id": request["request_id"],
            "session_id": asking,
            "title": "Smok needs your answer",
            "body": f"Change hello.py?\nedit hello · {tmp_path.name}",
            "soon": False,
        }
        client.post(
            f"/api/sessions/{asking}/approvals",
            json={"request_id": request["request_id"], "decision": "deny"},
        )
        assert next_waiting(stream) == []


def test_little_time_left_is_said_once_more(client):
    asking, request = ask(client)
    service = client.app.state.service
    session = service.sessions[asking]
    assert not attention.waiting(service)[0]["soon"]
    session.deadlines[request["request_id"]] = time.monotonic() + 60
    (row,) = attention.waiting(service)
    assert row["soon"] and row["title"] == "Smok needs your answer soon"
    assert "Without an answer in two minutes, Smok goes on without it, and asks" in row["body"]
    session.decide(request["request_id"], "deny")
    wait_for(client, asking, lambda view: not view["pending"])
    assert not session.deadlines


async def test_no_answer_allows_nothing_and_is_no_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.gui.service.APPROVAL_SECONDS", 0.01)
    service, _ = setup(tmp_path)
    try:
        session = service.open()
        prepared = SimpleNamespace(
            write=None, permission_data=lambda: {"name": "run_shell", "arguments": {}}
        )
        answer = await session.approve(prepared)
        assert not answer and isinstance(answer, Unanswered)
        assert not session.pending and not session.deadlines
    finally:
        await service.close()


@pytest.mark.parametrize(
    "data,expected",
    [
        ({"name": "edit_file", "path": "a.py", "diff": "--- a/a.py"}, "Change a.py?"),
        ({"name": "write_file", "path": "a.py", "diff": "--- /dev/null"}, "Create a.py?"),
        ({"name": "run_shell", "arguments": {"command": "deploy --key s3cret"}}, "Run a command?"),
        (
            {"name": "start_process", "arguments": {"command": "serve s3cret"}},
            "Start a command in the background?",
        ),
        (
            {"name": "oracle", "arguments": {"question": "s3cret"}},
            "Ask another model for a second opinion?",
        ),
        ({"name": "mcp_send", "arguments": {"body": "s3cret"}}, "Allow mcp_send?"),
    ],
)
def test_a_notification_never_shows_what_a_command_contains(data, expected):
    assert attention.question(data) == expected


def test_long_names_are_cut():
    text = attention.question({"diff": "--- a/x", "path": "deep/" * 60 + "file.py"})
    assert len(text) < 110 and text.endswith("…?")


def test_requests_of_other_apps_are_included(client):
    service = client.app.state.service
    identifier = client.post("/api/sessions", json={}).json()["id"]
    runtime = service.workbench_runtime
    runtime.tasks["run"] = None
    runtime.runs["run"] = {"native_id": "native", "session_id": identifier, "engine": "codex"}
    approvals = {"a": {"id": "a", "command": "echo s3cret"}, "b": {"id": "b"}}
    service.connections.runs["native"] = SimpleNamespace(approvals=approvals)
    try:
        rows = attention.waiting(service)
        assert [row["body"].splitlines()[0] for row in rows] == [
            "Let Codex run a command?",
            "Let Codex do something?",
        ]
        assert "s3cret" not in json.dumps(rows)
        listed = {row["id"]: row for row in client.get("/api/sessions").json()}
        assert listed[identifier]["state"] == "waiting"
    finally:
        runtime.tasks.pop("run")
        runtime.runs.pop("run")
        service.connections.runs.pop("native")


def test_the_choice_is_kept_for_every_project(client, tmp_path):
    assert client.get("/api/bootstrap").json()["notifications"] is None
    for wanted in (False, True, None):
        assert client.put("/api/notifications", json={"on": wanted}).json() == {"on": wanted}
        assert client.get("/api/bootstrap").json()["notifications"] is wanted
    for wrong in ({"on": "yes"}, {"on": 1}, {"off": True}):
        assert client.put("/api/notifications", json=wrong).status_code == 422
    foreign = {"origin": "https://evil.example"}
    assert client.put("/api/notifications", json={"on": True}, headers=foreign).status_code == 403
    client.put("/api/notifications", json={"on": False})
    other = tmp_path / "other"
    other.mkdir()
    _, app = setup(other)
    assert attention.choice(attention.choice_path(app)) is False


@pytest.mark.parametrize("text", ["", "{", "[]", '{"on": "yes"}', "\xff"])
def test_an_unreadable_choice_counts_as_none(tmp_path, text):
    path = tmp_path / "notifications.json"
    path.write_bytes(text.encode("latin-1"))
    assert attention.choice(path) is None


async def test_the_desktop_app_is_told_about_each_change_once(tmp_path, monkeypatch):
    rows, told = [], []
    host = SimpleNamespace(tell=lambda action, **data: told.append((action, data["requests"])))
    monkeypatch.setattr(attention, "waiting", lambda service: list(rows))
    path = tmp_path / "notifications.json"
    task = asyncio.create_task(attention.tell_desktop(None, host, path, interval=0.001))

    async def settle():
        await asyncio.sleep(0.05)
        return [requests for _, requests in told]

    try:
        assert await settle() == []
        rows.append({"id": "a", "body": "one"})
        assert await settle() == [[{"id": "a", "body": "one"}]]
        # Turned off: what is on screen is taken back, and nothing follows.
        path.write_text('{"on": false}')
        assert (await settle())[1:] == [[]]
        path.unlink()
        # Longer than a line the app reads.
        rows[:] = [{"id": str(index), "body": "ż" * 300} for index in range(20)]
        (sent,) = (await settle())[2:]
        assert 0 < len(sent) < 20 and len(json.dumps(sent)) <= attention.MAX_LINE
        assert {action for action, _ in told} == {"attention"}
    finally:
        task.cancel()


async def test_a_project_keeps_its_port_unless_that_is_taken(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    assert steady_port(root) == steady_port(root) != steady_port(tmp_path)
    assert 20_000 <= steady_port(root) < 30_000

    async def opened():
        manager = ProjectManager(registry=ProjectRegistry(tmp_path / "state" / "projects.json"))
        try:
            return int(re.search(r":(\d+)/", (await manager.open(root))["url"])[1])
        finally:
            await manager.close()

    with socket.socket() as other:
        other.bind(("127.0.0.1", steady_port(root)))
        other.listen()
        assert await opened() != steady_port(root)
    assert await opened() == steady_port(root)


async def test_a_port_the_person_chose_is_never_swapped(tmp_path):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        process = await asyncio.create_subprocess_exec(
            *[sys.executable, "-m", "smok.gui.launcher", "--no-browser"],
            *["--port", str(other.getsockname()[1])],
            stderr=asyncio.subprocess.PIPE,
        )
        _, errors = await asyncio.wait_for(process.communicate(), 30)
    assert process.returncode == 1 and b"smok gui:" in errors
