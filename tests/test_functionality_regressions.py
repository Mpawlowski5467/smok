"""Cross-workflow regressions found during the complete application audit."""

import asyncio
import copy
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, image, login, setup, wait_for

from smok.cli import parser, run_cli
from smok.journal import Journal
from smok.state import state_path, write_json
from smok.types import Event, Message, Text


@pytest.mark.parametrize("action_fails", [False, True])
async def test_journal_disk_failure_still_publishes_error_and_releases_action(
    tmp_path, monkeypatch, action_fails
):
    service, _ = setup(tmp_path)
    session = service.open()
    queue = asyncio.Queue()
    session.listeners.add(queue)

    def unavailable(*args, **kwargs):
        raise OSError("private storage path unavailable")

    async def perform(action, data):
        if action_fails:
            unavailable()

    monkeypatch.setattr(session, "perform", perform)
    monkeypatch.setattr(session.journal, "save", unavailable)
    monkeypatch.setattr(session.journal, "write", unavailable)
    try:
        session.start("reload", {})
        task = session.task
        await task
        assert task.exception() is None
        assert session.task is None and not session.busy
        assert session.verification_recorder is None
        assert session.verification["completion"] == "error"
        packets = []
        while not queue.empty():
            packets.append(queue.get_nowait())
        assert packets[-1]["type"] == "idle"
        assert any(
            event["type"] == "error" and "could not be saved" in event["data"]["message"]
            for event in packets
        )
        assert "private storage" not in str(packets)
    finally:
        await service.close()


@pytest.mark.parametrize("pieces", [200, 300, 900])
def test_a_page_that_falls_behind_gets_every_step_once(tmp_path, pieces):
    """The queue of a page holds 256 steps. After that it gets everything again at once,
    and the steps that were still waiting may be in there already."""
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        url = ORIGIN.replace("http:", "ws:") + f"/api/sessions/{identifier}/events"
        with client.websocket_connect(url) as ws:
            steps, last, snapshots, idle = [], 0, 0, 0

            async def burst():
                for number in range(pieces):
                    session.emit(Event("text_delta", {"text": f"[{number}]"}))
                session.emit(Event("tool_call", {"id": "edit", "name": "edit_file"}))
                session.emit(Event("idle"))

            while not idle:
                packet = ws.receive_json()
                if packet["type"] == "snapshot":
                    snapshots += 1
                    steps, last = packet["data"]["events"], packet["data"]["last_event"]
                    if snapshots == 1:
                        client.portal.call(burst)
                elif packet["type"] != "metadata":
                    # The page still has to hear of the end, but not to list a step again.
                    idle += packet["type"] == "idle"
                    if packet["number"] > last:
                        steps.append(packet)
        text = "".join(step["data"]["text"] for step in steps if step["type"] == "text_delta")
        assert snapshots == (1 if pieces < 256 else 2)
        assert text == "".join(f"[{number}]" for number in range(pieces))
        assert [step["type"] for step in steps if step["type"] != "text_delta"][-2:] == [
            "tool_call",
            "idle",
        ]
        assert sum(step["type"] == "tool_call" for step in steps) == 1


def test_unrelated_settings_and_provider_save_preserve_session_permissions(tmp_path):
    service, app = setup(tmp_path)
    service.config.update({"permissions": "full-auto"})
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifiers = [client.post("/api/sessions", json={}).json()["id"] for _ in range(2)]
        for identifier, mode in zip(identifiers, ["ask", "auto-edit"], strict=True):
            assert (
                client.patch(f"/api/sessions/{identifier}", json={"permissions": mode}).status_code
                == 200
            )
        # Settings forms may include the unchanged project-wide permission field.
        assert (
            client.put(
                "/api/settings", json={"permissions": "full-auto", "hidden_models": []}
            ).status_code
            == 200
        )
        before = client.get("/api/connections").json()["settings"]
        connected = client.post(
            "/api/connections/providers/local/connect",
            json={"revision": before["revision"], "model": "another-profile"},
        )
        assert connected.status_code == 200, connected.text
        assert [service.sessions[key].agent.policy.mode for key in identifiers] == [
            "ask",
            "auto-edit",
        ]
        # An actual change to project permissions still deliberately updates sessions.
        assert client.put("/api/settings", json={"permissions": "ask"}).status_code == 200
        assert all(service.sessions[key].agent.policy.mode == "ask" for key in identifiers)


async def test_settings_refresh_keeps_primary_model_after_a_plan_route(tmp_path):
    write_json(
        state_path(tmp_path, "settings.json"), {"team": {"routes": {"plan": "local/planner"}}}
    )
    service, _ = setup(tmp_path)
    try:
        session = service.open()
        session.agent.set_mode("plan")
        await session.perform("prompt", {"prompt": "Inspect the design"})
        assert session.agent.config.name == "local/planner"
        assert session.team.primary.name == "local/gui-test"
        await service.update_settings(
            {
                "profiles": {
                    "local/gui-test": {"temperature": 0.25},
                    "local/planner": {"temperature": 0.4},
                }
            }
        )
        assert session.team.primary.name == "local/gui-test"
        assert session.team.primary.temperature == 0.25
        assert session.team.active_config.name == "local/planner"
        assert session.agent.config.temperature == 0.4
        identifier = session.id
        await session.close()
        del service.sessions[identifier]
        session = service.open(resume=identifier)
        assert session.agent.config.name == "local/planner"
        assert session.team.primary.name == "local/gui-test"
        session.agent.set_mode("build")
        await session.perform("prompt", {"prompt": "Continue the task"})
        assert session.agent.config.name == "local/gui-test"
        assert session.agent.config.temperature == 0.25
        assert session.agent.usage.models["local/gui-test"]["requests"] == 1
    finally:
        await service.close()


async def test_cli_resume_retains_primary_route_and_explicit_model_overrides_it(
    tmp_path, monkeypatch, capsys
):
    from test_gui import Model

    write_json(
        state_path(tmp_path, "settings.json"), {"team": {"routes": {"plan": "local/planner"}}}
    )
    service, _ = setup(tmp_path)
    session = service.open()
    session.agent.set_mode("plan")
    await session.perform("prompt", {"prompt": "Inspect"})
    identifier = session.id
    assert session.agent.state()["primary_model"] == "local/gui-test"
    await service.close()
    monkeypatch.setattr("smok.cli.create_adapter", Model)
    arguments = ["-C", str(tmp_path), "--resume", identifier, "--mode", "build", "--json"]
    assert await run_cli(parser().parse_args([*arguments, "--prompt", "Continue"])) == 0
    _, state, _ = Journal.read(state_path(tmp_path, "sessions", identifier + ".jsonl"))
    assert state["model"] == state["primary_model"] == "local/gui-test"
    assert (
        await run_cli(
            parser().parse_args(
                [*arguments, "--model", "local/explicit", "--prompt", "Continue again"]
            )
        )
        == 0
    )
    _, state, _ = Journal.read(state_path(tmp_path, "sessions", identifier + ".jsonl"))
    assert state["model"] == state["primary_model"] == "local/explicit"
    capsys.readouterr()


@pytest.mark.parametrize("invalid", ["shape", "count", "data", "kind", "media", "capability"])
def test_prompt_preflight_rejects_before_acceptance_or_state_changes(tmp_path, invalid):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        picture = asdict(image())
        images = {
            "shape": {"unexpected": "mapping"},
            "count": [picture] * 5,
            "data": [{**picture, "data": "not-image-data"}],
            "kind": [{**picture, "type": "text"}],
            "media": [{**picture, "media_type": {"invalid": "type"}}],
            "capability": [picture],
        }[invalid]
        before_state = copy.deepcopy(session.agent.state())
        before_receipt = copy.deepcopy(session.verification)
        before_journal = session.journal.path.read_bytes()
        response = client.post(
            f"/api/sessions/{identifier}/actions",
            json={"action": "prompt", "data": {"prompt": "Keep this draft", "images": images}},
        )
        assert response.status_code == 409, response.text
        assert session.task is None and not session.busy
        assert session.agent.state() == before_state
        assert session.verification == before_receipt
        assert session.journal.path.read_bytes() == before_journal


def test_prompt_preflight_uses_next_route_and_checks_retained_image_history(tmp_path):
    write_json(
        state_path(tmp_path, "settings.json"), {"team": {"routes": {"plan": "local/planner"}}}
    )
    service, app = setup(tmp_path)
    service.config.update({"profiles": {"local/gui-test": {"vision": True}}})
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        path = f"/api/sessions/{identifier}"
        payload = {"action": "prompt", "data": {"prompt": "Look", "images": [asdict(image())]}}
        assert client.patch(path, json={"mode": "plan"}).status_code == 200
        # The selected primary supports vision, but the next plan route does not.
        assert client.post(path + "/actions", json=payload).status_code == 409
        assert client.patch(path, json={"mode": "build"}).status_code == 200
        assert client.post(path + "/actions", json=payload).status_code == 202
        wait_for(client, identifier, lambda view: not view["busy"])
        assert session.agent.usage.requests == 1
        assert client.patch(path, json={"mode": "plan"}).status_code == 200
        before = copy.deepcopy(session.agent.state())
        assert (
            client.post(
                path + "/actions", json={"action": "prompt", "data": {"prompt": "Continue"}}
            ).status_code
            == 409
        )
        assert session.agent.state() == before
        # Removing the incompatible retained image makes the same draft acceptable.
        session.agent.messages = [Message("user", [Text("Text-only retained context")])]
        assert (
            client.post(
                path + "/actions", json={"action": "prompt", "data": {"prompt": "Continue"}}
            ).status_code
            == 202
        )
        wait_for(client, identifier, lambda view: not view["busy"])
        assert session.agent.config.name == "local/planner"
