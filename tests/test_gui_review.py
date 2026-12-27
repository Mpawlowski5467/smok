import asyncio
import json
import os
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for

from smok.gui import server
from smok.gui.config import Configuration
from smok.gui.server import create_app
from smok.gui.service import Service
from smok.gui.setup_check import generation_check
from smok.models.context_limits import apply_context_limits
from smok.state import state_path
from smok.types import Event, ToolResult


def test_two_loopback_instances_keep_independent_browser_cookies(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    service1 = Service(first, factory=Model, model="local/gui-test")
    service2 = Service(second, factory=Model, model="local/gui-test")
    other_origin = "http://127.0.0.1:8766"
    app1 = create_app(first, service=service1, token="one", origin=ORIGIN)
    app2 = create_app(second, service=service2, token="two", origin=other_origin)
    with (
        TestClient(app1, base_url=ORIGIN, headers={"origin": ORIGIN}) as client1,
        TestClient(app2, base_url=other_origin, headers={"origin": other_origin}) as client2,
    ):
        assert client1.post("/api/login", json={"token": "one"}).status_code == 200
        client2.cookies.update(client1.cookies)
        assert client2.post("/api/login", json={"token": "two"}).status_code == 200
        client1.cookies.update(client2.cookies)
        assert app1.state.cookie_name != app2.state.cookie_name
        assert client1.get("/api/bootstrap").status_code == 200
        assert client2.get("/api/bootstrap").status_code == 200


async def test_settings_update_serializes_session_actions_and_creation(tmp_path, monkeypatch):
    service, app = setup(tmp_path)
    session = service.open()
    entered, release = asyncio.Event(), asyncio.Event()
    old_close = session.agent.tools.extensions.close

    async def delayed_close():
        entered.set()
        await release.wait()
        await old_close()

    monkeypatch.setattr(session.agent.tools.extensions, "close", delayed_close)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers={"origin": ORIGIN}
    ) as client:
        await client.post("/api/login", json={"token": "launch-secret"})
        updating = asyncio.create_task(
            client.put(
                "/api/settings",
                json={"permissions": "auto-edit", "mcp_servers": {"other": {"command": "other"}}},
            )
        )
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(ValueError, match="settings update"):
            session.start("reload", {})
        opening = asyncio.create_task(client.post("/api/sessions", json={}))
        acting = asyncio.create_task(
            client.post(f"/api/sessions/{session.id}/actions", json={"action": "reload"})
        )
        await asyncio.sleep(0)
        assert not opening.done() and not acting.done()
        release.set()
        assert (await updating).status_code == 200
        assert (await opening).status_code == 200
        assert (await acting).status_code == 202
        assert all(s.agent.policy.mode == "auto-edit" for s in service.sessions.values())
    await service.close()


async def test_unrelated_settings_keep_connected_servers(tmp_path, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    service, _ = setup(tmp_path)
    session = service.open()
    tools = session.agent.tools
    before = tools.extensions, tools.languages
    generation = tools.extensions.generation
    rules = [{"tool": "run_shell", "command": "make test", "match": "exact"}]
    for change in (
        {"permissions": "auto-edit"},
        {"allow_rules": rules},
        {"sandbox": {"backend": "docker"}},
        {"profiles": {"local/gui-test": {"max_output_tokens": 512}}},
    ):
        await service.update_settings(change)
        assert (tools.extensions, tools.languages) == before
        assert tools.extensions.generation == generation
    # The rest still applies to the open chat.
    assert session.agent.policy.mode == "auto-edit"
    assert tools.settings.data["allow_rules"][0]["command"] == "make test"
    assert tools.sandbox.backend == "docker"
    # New servers and new keys start fresh connections.
    await service.update_settings({"mcp_servers": {"other": {"command": "other"}}})
    assert tools.extensions is not before[0] and tools.languages is not before[1]
    assert tools.extensions.generation == generation + 1
    connected = tools.extensions
    await service.update_settings({"secrets": {"BRAVE_SEARCH_API_KEY": "fixture"}})
    assert tools.extensions is not connected
    await service.update_settings({"secrets": {"BRAVE_SEARCH_API_KEY": None}})
    await service.close()


async def test_settings_describe_web_search_and_any_model(tmp_path, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    service, app = setup(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers={"origin": ORIGIN}
    ) as client:
        assert (await client.get("/api/settings/model", params={"name": "x/y"})).status_code == 401
        await client.post("/api/login", json={"token": "launch-secret"})
        search = {"provider": "brave", "key": "BRAVE_SEARCH_API_KEY"}
        view = (await client.get("/api/settings")).json()
        assert view["web_search"] == {**search, "ready": False, "saved": False}
        view = (
            await client.put(
                "/api/settings", json={"secrets": {"BRAVE_SEARCH_API_KEY": "fixture-secret"}}
            )
        ).json()
        assert view["web_search"] == {**search, "ready": True, "saved": True}
        assert "fixture-secret" not in str(view)
        view = (
            await client.put("/api/settings", json={"secrets": {"BRAVE_SEARCH_API_KEY": None}})
        ).json()
        assert view["web_search"]["ready"] is False
        # A model found by discovery has settings before any are saved for it.
        row = (
            await client.get("/api/settings/model", params={"name": "ollama/not-saved:8b"})
        ).json()
        assert row["name"] == "ollama/not-saved:8b"
        assert row["adapter"] == "ollama" and row["max_output_tokens"] > 0
        assert "ollama/not-saved:8b" not in {
            model["name"] for model in (await client.get("/api/settings")).json()["all_models"]
        }
    config = {"web": {"search_provider": "searxng", "search_url": "http://127.0.0.1:8080/search"}}
    settings = type("Settings", (), {"data": config})
    assert Configuration.web_search(settings, {})["provider"] == "searxng"
    await service.close()


async def test_invalid_live_model_update_does_not_commit_partial_settings(tmp_path):
    def factory(config):
        if config.vision:
            raise ValueError("Unavailable model configuration")
        return Model(config)

    service, _ = setup(tmp_path, factory=factory)
    session = service.open()
    before = service.config.revision()
    extensions = session.agent.tools.extensions
    with pytest.raises(ValueError, match="Unavailable"):
        await service.update_settings(
            {"permissions": "full-auto", "profiles": {"local/gui-test": {"vision": True}}}
        )
    assert service.config.revision() == before
    assert session.agent.policy.mode == "ask"
    assert session.agent.tools.extensions is extensions
    assert not service.updating
    await service.close()


def test_settings_write_failure_rolls_back_files_and_keys(tmp_path, monkeypatch):
    import smok.gui.config as module

    monkeypatch.delenv("SMOK_TEST_API_KEY", raising=False)
    config = Configuration(tmp_path)
    config.update({"permissions": "ask"})
    before = config.revision()
    original = module.write_json

    def failing_write(path, value):
        if path == state_path(tmp_path, "settings.json"):
            raise OSError("simulated disk failure")
        return original(path, value)

    monkeypatch.setattr(module, "write_json", failing_write)
    with pytest.raises(OSError, match="disk failure"):
        config.update({"permissions": "full-auto", "secrets": {"SMOK_TEST_API_KEY": "test-secret"}})
    assert config.revision() == before
    assert "SMOK_TEST_API_KEY" not in os.environ


def test_hidden_catalog_models_and_reset_overrides_remain_distinct(tmp_path):
    source = tmp_path / "models.yaml"
    source.write_text("models:\n  local/catalog: {}\n")
    config = Configuration(tmp_path, model="local/gui-test", config_path=source)
    bundled = next(m for m in config.view()["models"] if m["name"] != "local/gui-test")
    name = bundled["name"]
    view = config.update({"hidden_models": [name], "profiles": {name: {"vision": True}}})
    assert name not in {m["name"] for m in view["models"]}
    assert next(m for m in view["all_models"] if m["name"] == name)["has_override"]
    view = config.update({"profiles": {}, "hidden_models": []})
    restored = next(m for m in view["models"] if m["name"] == name)
    assert not restored["has_override"] and restored["profile_source"] == "config"


class SetupModel:
    def __init__(self, config):
        self.config, self.name = config, config.name
        self.calls = 0

    async def stream(self, system, messages, tools):
        assert [tool.name for tool in tools] == ["read_file"]
        assert self.config.max_output_tokens <= 512 and not self.config.count_tokens
        if self.calls == 0:
            yield Event(
                "tool_call",
                {
                    "id": "fixture-read",
                    "name": "read_file",
                    "arguments": json.dumps({"path": "setup-check.txt"}),
                },
            )
            reason = "tool_calls"
        else:
            result = next(
                block
                for message in reversed(messages)
                for block in message.content
                if isinstance(block, ToolResult)
            )
            yield Event("text_delta", {"text": result.content.split("1 | ")[1].strip()})
            reason = "stop"
        self.calls += 1
        yield Event("usage", {"input_tokens": 100, "output_tokens": 20})
        yield Event("stop", {"reason": reason})


async def test_generation_check_uses_disposable_files_and_real_tool_round_trip(tmp_path):
    (tmp_path / "private.txt").write_text("untouched")
    service = Service(tmp_path, model="local/setup-fixture", factory=SetupModel)
    report = await generation_check(service)
    assert report["ok"] and report["generation_requests"] == 2
    assert [row["status"] for row in report["checks"]] == ["ok", "ok"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["private.txt"]
    assert not service.sessions


def test_generation_route_is_explicit_and_receipt_does_not_claim_final_verification(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert client.post("/api/diagnostics", json={}).json()["generation_requests"] == 0
        service.factory = SetupModel
        report = client.post("/api/diagnostics", json={"generate": True}).json()
        assert report["ok"] and report["generation_requests"] == 2
        service.factory = Model
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.patch(path, json={"permissions": "auto-edit"})
        client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": "edit hello"}})
        wait_for(client, identifier, lambda view: not view["busy"])
        receipt = client.get(path + "/verification").json()
        assert receipt["changed_files"] == ["hello.py"]
        assert "+after" in receipt["diff"] and receipt["completion"] == "complete"
        assert receipt["final_bytes_verified"] is False
        assert not receipt["checks"]
        client.post(path + "/actions", json={"action": "reload"})
        wait_for(client, identifier, lambda view: not view["busy"])
        receipt = client.get(path + "/verification").json()
        assert receipt["changed_files"] == [] and receipt["completion"] == "action_finished"


async def test_generation_check_rejects_malformed_tool_arguments_without_crashing(tmp_path):
    class Malformed(SetupModel):
        async def stream(self, system, messages, tools):
            yield Event("tool_call", {"id": "invalid", "name": "read_file", "arguments": "null"})
            yield Event("stop", {"reason": "tool_calls"})

    service = Service(tmp_path, model="local/setup-fixture", factory=Malformed)
    report = await generation_check(service)
    assert not report["ok"]
    assert report["generation_requests"] <= report["limits"]["requests"]


def test_watch_socket_attaches_live_listener_after_another_tab_resumes(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        assert client.delete(path).status_code == 200
        with client.websocket_connect(ORIGIN.replace("http:", "ws:") + path + "/events") as ws:
            assert ws.receive_json()["data"]["owned"] is False
            assert client.post("/api/sessions", json={"resume": identifier}).status_code == 200
            for _ in range(4):
                packet = ws.receive_json()
                if packet["type"] == "snapshot" and packet["data"]["owned"]:
                    break
            else:
                pytest.fail("Watch socket did not observe session ownership")
            # The following loop gives the server a turn after a read-only snapshot.
            client.get(path)
            assert service.sessions[identifier].listeners


def test_the_end_of_a_message_brings_its_checkpoint_at_once(tmp_path, monkeypatch):
    """It used to come up to two seconds later, with buttons named after the one before."""
    # While the clock stands still, nothing is sent merely because it is time again.
    clock = [0]
    monkeypatch.setattr(server, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    (tmp_path / "hello.py").write_text("before\n")
    _, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.patch(path, json={"permissions": "auto-edit"})
        packets = []
        with client.websocket_connect(ORIGIN.replace("http:", "ws:") + path + "/events") as ws:

            def until_idle():
                while not packets or packets[-1]["type"] != "idle":
                    packets.append(ws.receive_json())

            client.post(
                path + "/actions", json={"action": "prompt", "data": {"prompt": "edit hello"}}
            )
            until_idle()
            # A second action, so that a missing answer fails here and does not wait for ever.
            wait_for(client, identifier, lambda view: not view["busy"])
            client.post(path + "/actions", json={"action": "reload"})
            packets.append(ws.receive_json())
            clock[0] = 1e9  # The server notices a closed connection only when it sends.
        assert packets[-1]["type"] == "metadata" and packets[-1]["data"]["busy"] is False
        (checkpoint,) = packets[-1]["data"]["checkpoints"]
        assert checkpoint["changes"] == ["hello.py"] and checkpoint["at"]

        found = client.get(f"{path}/checkpoints/{checkpoint['id']}").json()
        assert found == {"id": checkpoint["id"], "changes": [], "unrestorable": []}
        assert client.get(f"{path}/checkpoints/99").status_code == 409


def test_a_tested_context_limit_is_not_called_the_users_own(tmp_path):
    config = Service(tmp_path, model="local/gui-test", factory=Model).config
    name = "ollama/gemma4:26b"

    def limits(**profile):
        config.data["profiles"] = {name: profile} if profile else {}
        return config.resolve(name).context_limits

    assert limits()["tested"] and limits()["manual_context_tokens"] == 65536
    # Another of its settings changes nothing about where the limit came from.
    assert limits(temperature=0.5)["tested"]
    assert "tested" not in limits(context_window=65536)
    assert "tested" not in limits(context_mode="auto")
    assert "tested" not in config.resolve("local/gui-test").context_limits
    # What the running model reports is put with it and keeps that.
    config.data["profiles"] = {}
    selected = config.resolve(name)
    reported = apply_context_limits(selected, {"runtime_context_tokens": 32768})
    assert reported.context_limits["tested"]
    config.observe_context(selected, {"runtime_context_tokens": 32768})
    assert config.resolve(name).context_limits["tested"]
