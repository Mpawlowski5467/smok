"""Main picker discovery never generates, downloads, or rewrites model profiles."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup

from smok.gui.config import Configuration
from smok.gui.model_catalog import ModelCatalog, attach_model_catalog, discover_ollama
from smok.models.profiles import resolve_model
from smok.models.providers import DiscoveryError, provider_catalog
from smok.types import Event


class Native:
    def __init__(self):
        self.calls = []
        self.logins = []
        self.accounts = [
            {"id": "codex", "authenticated": True, "auth_kind": "subscription"},
            {"id": "claude-code", "authenticated": False, "installed": True},
        ]

    def login_snapshots(self):
        return self.logins

    async def status(self):
        self.calls.append("status")
        return {"connections": self.accounts}

    async def models(self, provider):
        self.calls.append(provider)
        return {
            "models": [{"id": "frontier", "label": "Frontier"}],
            "note": "Account access untested.",
        }


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    for key in {p["api_key_env"] for p in provider_catalog()} | {
        "OLLAMA_BASE_URL",
        "SMOK_BASE_URL",
        "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL",
        "SMOK_MODEL",
    }:
        monkeypatch.delenv(key, raising=False)
    config = Configuration(tmp_path, model="ollama/current")
    service = SimpleNamespace(config=config, connections=Native())
    calls = []

    async def discover(config, key):
        calls.append((config, key))
        return {"models": [{"id": "extra"}], "truncated": False}

    async def ollama(config, key):
        calls.append((config, key))
        return {
            "models": [
                {
                    "id": "current",
                    "kind": "chat",
                    "selectable": True,
                    "tools": True,
                    "vision": True,
                },
                {"id": "added", "kind": "chat", "selectable": True, "tools": True, "vision": False},
                {"id": "vector", "kind": "embedding", "selectable": False},
                {"id": "remote:cloud", "kind": "chat", "cloud": True},
            ],
            "truncated": False,
        }

    monkeypatch.setattr("smok.gui.model_catalog.discover_models", discover)
    monkeypatch.setattr("smok.gui.model_catalog.discover_ollama", ollama)
    return ModelCatalog(service), calls


async def test_connected_models_and_all_local_tags_share_a_transient_picker(catalog, monkeypatch):
    catalog, calls = catalog
    monkeypatch.setenv("OPENAI_API_KEY", "api-secret-never-echo")
    before = catalog.service.config.revision()
    result = await catalog.view()
    rows = {row["selector"]: row for row in result["models"]}
    assert {
        "ollama/added",
        "ollama/current",
        "ollama/vector",
        "local/extra",
        "openai/extra",
        "native:codex:frontier",
    } <= rows.keys()
    assert not rows["ollama/vector"]["selectable"]
    assert rows["ollama/vector"]["kind"] == "embedding"
    assert not rows["ollama/remote:cloud"]["local"]
    assert rows["ollama/remote:cloud"]["source"] == "api"
    assert not rows["native:codex:frontier"]["requires_api_billing"]
    assert catalog.service.connections.calls == ["status", "codex"]
    assert "api-secret-never-echo" not in str(result)
    assert catalog.service.config.revision() == before
    assert not catalog.service.config.path.exists()
    assert [config.name for config, _ in calls].count("openai/_discovery") == 1
    assert not any(config.name.startswith("openai-chat/") for config, _ in calls)
    assert not any(config.name.startswith("anthropic/") for config, _ in calls)


async def test_hidden_models_and_saved_custom_endpoints_do_not_get_replaced(catalog):
    catalog, _ = catalog
    catalog.service.config.update(
        {
            "profiles": {
                "ollama/added": {"base_url": "http://127.0.0.1:9999/v1"},
                "custom/saved": {"base_url": "https://selected.example/v1"},
            },
            "hidden_models": ["ollama/vector", "ollama/current"],
        }
    )
    result = await catalog.view()
    rows = {row["selector"]: row for row in result["models"]}
    assert "ollama/vector" not in rows
    assert rows["ollama/current"]["available"]  # A current default remains visible.
    assert rows["ollama/added"]["source"] == "saved"
    assert not rows["ollama/added"]["available"]
    assert rows["custom/saved"]["source"] == "saved"
    assert catalog.service.config.resolve("ollama/added").base_url == "http://127.0.0.1:9999/v1"


async def test_unexpected_provider_routes_never_receive_keys(catalog, monkeypatch):
    catalog, calls = catalog
    monkeypatch.setenv("OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unexpected.example/v1")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://192.168.1.8:11434/v1")
    result = await catalog.view()
    sources = {row["id"]: row for row in result["sources"]}
    assert sources["openai"]["status"] == "error"
    assert sources["ollama"]["status"] == "error"
    assert not any(config.name.startswith(("openai/", "ollama/")) for config, _ in calls)
    assert "private-key" not in str(result)
    assert "unexpected.example" not in str(result)


async def test_cache_is_copied_coalesced_and_invalidates_for_auth_or_settings(catalog, monkeypatch):
    catalog, calls = catalog
    first, second = await asyncio.gather(catalog.view(), catalog.view())
    assert len(calls) == 2
    first["models"].clear()
    assert second["models"]
    await catalog.view()
    assert len(calls) == 2
    await catalog.view(refresh=True)
    assert len(calls) == 4
    catalog.service.connections.logins = [{"id": "new-login", "status": "completed"}]
    await catalog.view()
    assert len(calls) == 6
    monkeypatch.setenv("ANTHROPIC_API_KEY", "new-key")
    await catalog.view()
    assert len(calls) == 9
    catalog.service.config.update({"hidden_models": ["ollama/added"]})
    assert "ollama/added" not in {row["selector"] for row in (await catalog.view())["models"]}


async def test_missing_local_server_retains_saved_model_and_explains_source(catalog, monkeypatch):
    catalog, _ = catalog

    async def unavailable(*_):
        raise DiscoveryError("connection", "This local server is not running.")

    monkeypatch.setattr("smok.gui.model_catalog.discover_models", unavailable)
    monkeypatch.setattr("smok.gui.model_catalog.discover_ollama", unavailable)
    result = await catalog.view()
    current = next(row for row in result["models"] if row["selector"] == "ollama/current")
    assert current["source"] == "saved" and not current["available"]
    assert (
        next(row for row in result["sources"] if row["id"] == "ollama")["status"] == "unavailable"
    )


async def test_auth_change_during_discovery_does_not_certify_stale_snapshot(catalog, monkeypatch):
    catalog, calls = catalog
    original = catalog.service.connections.status

    async def changed():
        result = await original()
        monkeypatch.setenv("ANTHROPIC_API_KEY", "connected-while-loading")
        return result

    catalog.service.connections.status = changed
    first = await catalog.view()
    assert not any(row["selector"] == "anthropic/extra" for row in first["models"])
    second = await catalog.view()
    assert any(row["selector"] == "anthropic/extra" for row in second["models"])
    assert len(calls) == 5


async def test_concurrent_explicit_refreshes_share_discovery(catalog):
    catalog, calls = catalog
    await catalog.view()
    await asyncio.gather(catalog.view(refresh=True), catalog.view(refresh=True))
    assert len(calls) == 4


async def test_large_gateway_does_not_crowd_out_account_models(catalog, monkeypatch):
    catalog, _ = catalog
    monkeypatch.setattr("smok.gui.model_catalog.MAX_MODELS", 3)
    result = await catalog.view()
    assert len(result["models"]) == 3
    assert result["truncated"]
    assert "native:codex:frontier" in {row["selector"] for row in result["models"]}


async def test_native_errors_and_timeout_preserve_local_catalog(catalog, monkeypatch):
    catalog, _ = catalog

    async def slow():
        await asyncio.sleep(10)

    catalog.service.connections.status = slow
    monkeypatch.setattr("smok.gui.model_catalog.NATIVE_SECONDS", 0.01)
    result = await catalog.view()
    assert any(row["selector"] == "ollama/added" for row in result["models"])
    assert next(row for row in result["sources"] if row["id"] == "native")["status"] == "error"


async def test_native_api_account_directs_user_to_api_connection(catalog):
    catalog, _ = catalog
    catalog.service.connections.accounts = [
        {"id": "codex", "authenticated": True, "auth_kind": "api"}
    ]
    result = await catalog.view()
    row = next(row for row in result["models"] if row["engine"] == "codex")
    assert row["requires_api_billing"]
    assert not row["selectable"]
    assert "API key connection" in row["note"]


async def test_saved_account_default_requires_connected_subscription(catalog):
    catalog, _ = catalog
    config = catalog.service.config
    config.update({"default_model": "native:codex:frontier"})
    catalog.service.connections.accounts = [{"id": "codex", "authenticated": False}]
    result = await catalog.view()
    row = next(row for row in result["models"] if row["selector"] == "native:codex:frontier")
    assert row["source"] == "native" and not row["selectable"]
    assert row["provider_label"] == "OpenAI account"
    catalog.service.connections.accounts[0].update(authenticated=True, auth_kind="subscription")
    result = await catalog.view(refresh=True)
    row = next(row for row in result["models"] if row["selector"] == "native:codex:frontier")
    assert row["selectable"]


async def test_native_catalog_respects_full_http_selector_limit(catalog, monkeypatch):
    catalog, _ = catalog

    async def models(provider):
        return {"models": [{"id": "x" * 199}]}

    monkeypatch.setattr(catalog.service.connections, "models", models)
    result = await catalog.view()
    row = next(row for row in result["models"] if row["source"] == "native")
    assert not row["selectable"]
    assert "selector limit" in row["note"]


async def test_account_choices_follow_provider_ranking_instead_of_alphabetical_order(
    catalog, monkeypatch
):
    catalog, _ = catalog

    async def models(provider):
        return {"models": [{"id": "a-older", "priority": 20}, {"id": "z-current", "priority": 1}]}

    monkeypatch.setattr(catalog.service.connections, "models", models)
    result = await catalog.view()
    assert [row["model"] for row in result["models"] if row["source"] == "native"] == [
        "z-current",
        "a-older",
    ]


async def test_ollama_metadata_classifies_embeddings_and_cloud_without_generating():
    requests = []

    def handle(request):
        requests.append(request)
        assert request.url.path in {"/api/tags", "/api/show", "/api/ps"}
        if request.url.path == "/api/ps":
            assert request.method == "GET"
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/tags":
            assert request.method == "GET"
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "chat"},
                        {"name": "embedding"},
                        {"name": "hosted", "remote_host": "https://ollama.com"},
                        {"name": "chat"},
                    ]
                },
            )
        assert request.method == "POST"
        import json

        model = json.loads(request.content)["model"]
        return httpx.Response(
            200,
            json={
                "capabilities": ["embedding"]
                if model == "embedding"
                else ["completion", "tools", "vision"]
            },
        )

    result = await discover_ollama(
        resolve_model("ollama/test"), None, transport=httpx.MockTransport(handle)
    )
    assert len(requests) == 5
    rows = {row["id"]: row for row in result["models"]}
    assert rows["chat"]["kind"] == "chat"
    assert rows["chat"]["tools"] and rows["chat"]["vision"]
    assert rows["embedding"]["kind"] == "embedding" and not rows["embedding"]["selectable"]
    assert rows["hosted"]["cloud"]


async def test_ollama_metadata_errors_are_bounded_and_do_not_hide_tags(monkeypatch):
    monkeypatch.setattr("smok.gui.model_catalog.MAX_OLLAMA_DETAILS", 1)
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "first"}, {"name": "second"}]})
        return httpx.Response(302, headers={"location": "https://untrusted.example"})

    result = await discover_ollama(
        resolve_model("ollama/test"), None, transport=httpx.MockTransport(handle)
    )
    assert len(requests) == 3
    assert len(result["models"]) == 2
    assert all(row["kind"] == "unknown" for row in result["models"])


def test_catalog_routes_use_existing_gui_auth_and_refresh_guards(tmp_path, monkeypatch):
    service, app = setup(tmp_path)
    if not hasattr(service, "model_catalog"):
        attach_model_catalog(app, service)
    calls = []

    async def view(*, refresh=False):
        calls.append(refresh)
        return {"models": [], "sources": [], "updated_at": "now"}

    monkeypatch.setattr(service.model_catalog, "view", view)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        assert client.get("/api/model-catalog").status_code == 401
        assert client.post("/api/model-catalog/refresh").status_code == 401
        login(client)
        assert client.get("/api/model-catalog").status_code == 200
        assert client.post("/api/model-catalog/refresh").status_code == 200
        assert (
            client.post(
                "/api/model-catalog/refresh", headers={"origin": "https://evil.example"}
            ).status_code
            == 403
        )
    assert calls == [False, True]


async def test_new_projects_choose_installed_tool_model_without_changing_saved_default(catalog):
    catalog, _ = catalog
    config = catalog.service.config
    config.initial_model = None
    before = config.revision()
    selection = await catalog.default_selection()
    assert selection["selector"] == "ollama/added"
    assert selection["automatic"] and selection["available"]
    assert config.resolve().name == "ollama/added"
    assert config.view()["default_model"] == "ollama/added"
    assert config.revision() == before
    assert not config.path.exists()
    row = next(
        row for row in (await catalog.view())["models"] if row["selector"] == "ollama/qwen3.6:27b"
    )
    assert row["availability"] == "missing" and not row["selectable"]
    assert "not installed" in row["reason"]


@pytest.mark.parametrize("source", ["saved", "launch", "environment", "config"])
async def test_explicit_defaults_are_never_replaced_by_discovery(catalog, monkeypatch, source):
    catalog, _ = catalog
    config = catalog.service.config
    config.initial_model = None
    if source == "saved":
        config.update({"default_model": "ollama/selected-but-missing"})
    elif source == "launch":
        config.initial_model = "ollama/selected-but-missing"
    elif source == "environment":
        monkeypatch.setenv("SMOK_MODEL", "ollama/selected-but-missing")
    else:
        config.config_path = config.root / "models.yaml"
        config.config_path.write_text("default_model: ollama/selected-but-missing\n")
    selection = await catalog.default_selection()
    assert selection["selector"] == "ollama/selected-but-missing"
    assert not selection["automatic"] and not selection["available"]
    assert config.resolve().name == "ollama/selected-but-missing"


async def test_no_tool_capable_local_default_prompts_without_selecting_subscription(
    catalog, monkeypatch
):
    catalog, _ = catalog
    catalog.service.config.initial_model = None

    async def discovered(*_):
        return {"models": [{"id": "text-only", "kind": "chat", "tools": False}, {"id": "unknown"}]}

    monkeypatch.setattr("smok.gui.model_catalog.discover_ollama", discovered)
    result = await catalog.view()
    assert result["default_selection"]["selector"] is None
    assert "Choose a model" in result["default_selection"]["reason"]
    rows = {row["selector"]: row for row in result["models"]}
    assert not rows["ollama/text-only"]["selectable"]
    assert rows["ollama/unknown"]["selectable"]
    assert rows["native:codex:frontier"]["selectable"]


async def test_discovered_vision_enriches_effective_profile_without_persistence(catalog):
    catalog, _ = catalog
    config = catalog.service.config
    assert not config.resolve("ollama/current").vision
    before = config.revision()
    rows = {row["selector"]: row for row in (await catalog.view())["models"]}
    assert config.resolve("ollama/current").vision and rows["ollama/current"]["vision"]
    assert config.revision() == before and not config.path.exists()
    # The same selector at another endpoint does not inherit local capabilities.
    assert not config.resolve("ollama/current", base_url="http://127.0.0.1:9999/v1").vision
    config.base_url = "http://127.0.0.1:8888/v1"
    assert not config.resolve("ollama/current").vision


@pytest.mark.parametrize("source", ["profile", "config_model", "config_provider"])
async def test_discovery_preserves_explicit_vision_overrides(catalog, source):
    catalog, _ = catalog
    config = catalog.service.config
    if source == "profile":
        config.update(
            {"profiles": {"ollama/current": {"vision": False}, "ollama/added": {"vision": True}}}
        )
    else:
        config.config_path = config.root / "models.yaml"
        if source == "config_model":
            config.config_path.write_text(
                "models:\n  ollama/current:\n    vision: false\n  ollama/added:\n    vision: true\n"
            )
        else:
            config.config_path.write_text(
                "providers:\n  ollama:\n    vision: false\n"
                "models:\n  ollama/added:\n    vision: true\n"
            )
    rows = {row["selector"]: row for row in (await catalog.view())["models"]}
    assert not config.resolve("ollama/current").vision and not rows["ollama/current"]["vision"]
    assert config.resolve("ollama/added").vision and rows["ollama/added"]["vision"]


async def test_runtime_readiness_tracks_real_tools_across_refresh_and_restart(catalog):
    catalog, calls = catalog
    catalog.service.config.initial_model = None
    await catalog.view()
    config = catalog.service.config.resolve("ollama/current")
    for event in [
        Event("turn_started", {}),
        Event("tool_call", {"name": "read_file"}),
        Event("tool_result", {"is_error": False}),
        Event("turn_finished", {"reason": "complete"}),
    ]:
        catalog.record_event(config, event, session_id="one")
    result = await catalog.view()
    row = next(row for row in result["models"] if row["selector"] == config.name)
    assert row["runtime"]["status"] == "tools_tested"
    assert result["default_selection"]["selector"] == config.name
    assert len(calls) == 2  # Runtime annotations do not run discovery or inference.
    restarted = ModelCatalog(catalog.service)
    result = await restarted.view()
    row = next(row for row in result["models"] if row["selector"] == config.name)
    assert row["runtime"]["tools_tested_at"]
    assert row["runtime"]["status"] == "tools_tested"
    different = catalog.service.config.resolve(config.name, base_url="http://127.0.0.1:9999/v1")
    assert catalog._runtime_key(different) not in restarted.readiness


@pytest.mark.parametrize(
    "message,status",
    [
        ("HTTP 404 model unavailable private-secret", "unavailable"),
        ("Model does not support tools private-secret", "unsupported"),
        ("Connection error private-secret", "failed"),
    ],
)
async def test_runtime_failure_metadata_has_safe_reason_and_keeps_retry_available(
    catalog, message, status
):
    catalog, _ = catalog
    config = catalog.service.config.resolve("native:codex:frontier")
    for event in [
        Event("turn_started", {}),
        Event("error", {"message": message}),
        Event("turn_finished", {"reason": "error"}),
    ]:
        catalog.record_event(config, event, session_id="one")
    result = await catalog.view()
    row = next(row for row in result["models"] if row["selector"] == config.name)
    assert row["runtime"]["status"] == status and row["selectable"]
    assert "private-secret" not in str(result)
    assert "private-secret" not in catalog.readiness_path.read_text()


async def test_cancelled_or_worker_turns_do_not_certify_main_model(catalog):
    catalog, _ = catalog
    config = catalog.service.config.resolve("ollama/current")
    for event in [
        Event("turn_started", {}),
        Event("text_delta", {"text": "hello"}),
        Event("tool_result", {"worker": "other", "is_error": False}),
        Event("turn_finished", {"reason": "cancelled"}),
    ]:
        catalog.record_event(config, event, session_id="one")
    assert not catalog.readiness
    for event in [
        Event("turn_started", {}),
        Event("text_delta", {"text": "hello"}),
        Event("tool_result", {"is_error": True}),
        Event("turn_finished", {"reason": "complete"}),
    ]:
        catalog.record_event(config, event, session_id="two")
    result = await catalog.view()
    row = next(row for row in result["models"] if row["selector"] == config.name)
    assert row["runtime"]["status"] == "responded"
    assert row["runtime"]["tools_tested_at"] is None


@pytest.mark.parametrize("passes", [True, False])
async def test_explicit_setup_check_records_actual_tool_outcome(catalog, passes):
    from test_gui_review import SetupModel

    from smok.gui.setup_check import generation_check

    class ChatOnly(SetupModel):
        async def stream(self, system, messages, tools):
            yield Event("text_delta", {"text": "I did not read the fixture."})
            yield Event("stop", {"reason": "stop"})

    catalog, _ = catalog
    service = catalog.service
    service.model_catalog = catalog
    service.root = service.config.root
    service.factory = SetupModel if passes else ChatOnly
    report = await generation_check(service, "ollama/current")
    row = next(
        row for row in (await catalog.view())["models"] if row["selector"] == "ollama/current"
    )
    assert report["ok"] is passes
    assert row["runtime"]["status"] == ("tools_tested" if passes else "failed")
    assert row["runtime"]["source"] == "setup_check"


def test_optional_readiness_persistence_failure_never_interrupts_chat(catalog, monkeypatch):
    catalog, _ = catalog

    def unwritable(*_):
        raise ValueError("Protected state path")

    monkeypatch.setattr("smok.gui.model_catalog.write_json", unwritable)
    config = catalog.service.config.resolve("ollama/current")
    for event in [
        Event("turn_started", {}),
        Event("text_delta", {"text": "A normal response."}),
        Event("turn_finished", {"reason": "complete"}),
    ]:
        catalog.record_event(config, event, session_id="one")
    assert next(iter(catalog.readiness.values()))["status"] == "responded"
