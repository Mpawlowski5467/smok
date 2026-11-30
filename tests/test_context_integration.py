"""Context facts flow into real configuration/sessions without becoming overrides."""

import json
from types import SimpleNamespace

import pytest

from smok.gui.config import Configuration
from smok.gui.context_observations import TTL_SECONDS
from smok.gui.model_catalog import ModelCatalog
from smok.gui.service import Service
from smok.models.context_limits import codex_context_limits
from smok.models.providers import provider_catalog
from smok.types import Event


@pytest.fixture(autouse=True)
def isolated_model_environment(monkeypatch):
    for name in {provider["api_key_env"] for provider in provider_catalog()} | {
        "SMOK_MODEL",
        "SMOK_BASE_URL",
        "OLLAMA_BASE_URL",
        "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL",
    }:
        monkeypatch.delenv(name, raising=False)


def discovered(configuration, name, metadata, **route):
    current = configuration.resolve(name)
    configuration.apply_discovered_capabilities(
        {
            name: {
                "base_url": current.base_url,
                "api_key_env": current.api_key_env,
                "context_limits": metadata,
                **route,
            }
        }
    )


def test_frontier_metadata_selects_usable_capacity_without_saving_discovered_defaults(tmp_path):
    name = "native:codex:context-fixture"
    config = Configuration(tmp_path, model=name, load_keys=False)
    config.data = {"profiles": {name: {"max_output_tokens": 16000}}}
    before = json.dumps(config.data, sort_keys=True)
    discovered(
        config,
        name,
        {
            "model_max_tokens": 272000,
            "model_max_source": "Fixture official CLI model catalog",
            "effective_context_percent": 95,
            "max_output_tokens": 32000,
        },
    )
    resolved = config.resolve()
    assert resolved.context_mode == "auto"
    assert resolved.context_window == 258400
    assert resolved.max_output_tokens == 16000
    assert resolved.context_limits["model_max_tokens"] == 272000
    assert resolved.context_limits["runtime_context_tokens"] is None
    assert resolved.context_limits["requested_context_tokens"] == 272000
    assert json.dumps(config.data, sort_keys=True) == before
    assert not config.path.exists()


def test_codex_overridable_maximum_is_not_limited_by_the_cli_default_window(tmp_path):
    name = "native:codex:context-fixture"
    config = Configuration(tmp_path, model=name, load_keys=False)
    discovered(
        config,
        name,
        codex_context_limits(
            {
                "max_context_window": 872000,
                "context_window": 272000,
                "effective_context_window_percent": 95,
                "max_output_tokens": 32000,
            }
        ),
    )
    resolved = config.resolve()
    assert resolved.context_window == 828400
    assert resolved.context_limits["model_max_tokens"] == 872000
    assert resolved.context_limits["runtime_configured_tokens"] == 272000
    assert resolved.context_limits["requested_context_tokens"] == 872000
    assert resolved.context_limits["model_max_source"].endswith("max_context_window")
    assert resolved.context_limits["runtime_configured_source"].endswith("context_window")


def test_local_auto_uses_loaded_allocation_and_sends_that_size_without_assuming_trained_maximum(
    tmp_path,
):
    name = "ollama/context-fixture"
    config = Configuration(tmp_path, model=name, load_keys=False)
    metadata = {
        "model_max_tokens": 262144,
        "model_max_source": "Fixture model architecture",
        "runtime_context_tokens": 32768,
        "runtime_source": "Fixture loaded allocation",
        "runtime_configured_tokens": 65536,
        "runtime_configured_source": "Fixture num_ctx parameter",
    }
    discovered(config, name, metadata)
    resolved = config.resolve()
    assert resolved.adapter == "ollama"
    assert resolved.context_window == 32768
    assert resolved.context_limits["requested_context_tokens"] == 32768
    assert resolved.context_limits["runtime_configured_tokens"] == 65536
    assert resolved.context_limits["model_max_tokens"] == 262144
    discovered(config, name, {**metadata, "runtime_context_tokens": 131072})
    assert config.resolve().context_window == 131072
    assert config.resolve().context_limits["requested_context_tokens"] == 131072


def test_manual_ceiling_and_output_preference_survive_clamping_and_later_runtime_growth(tmp_path):
    name = "native:claude-code:opus"
    config = Configuration(tmp_path, model=name, load_keys=False)
    config.data = {"profiles": {name: {"context_window": 200000, "max_output_tokens": 40000}}}
    metadata = {
        "runtime_context_tokens": 100000,
        "runtime_source": "Fixture account runtime",
        "max_output_tokens": 16000,
    }
    discovered(config, name, metadata)
    resolved = config.resolve()
    assert resolved.context_mode == "manual"
    assert resolved.context_window == 100000
    assert resolved.max_output_tokens == 16000
    assert resolved.context_limits["manual_context_tokens"] == 200000
    assert resolved.context_limits["configured_output_tokens"] == 40000
    assert any("capped" in note for note in resolved.context_limits["notes"])
    discovered(
        config, name, {**metadata, "runtime_context_tokens": 250000, "max_output_tokens": 64000}
    )
    enlarged = config.resolve()
    assert enlarged.context_window == 200000
    assert enlarged.max_output_tokens == 40000
    assert config.data["profiles"][name]["context_window"] == 200000


def test_auto_mode_ignores_a_saved_or_inherited_working_window(tmp_path):
    name = "custom/context-fixture"
    path = tmp_path / "models.yaml"
    path.write_text("providers:\n  custom:\n    context_window: 8192\n    max_output_tokens: 512\n")
    config = Configuration(tmp_path, model=name, config_path=path, load_keys=False)
    config.data = {"profiles": {name: {"context_mode": "auto", "context_window": 16384}}}
    discovered(config, name, {"model_max_tokens": 131072, "model_max_source": "Fixture endpoint"})
    resolved = config.resolve()
    assert resolved.context_mode == "auto"
    assert resolved.context_window == 131072
    assert resolved.max_output_tokens == 512
    assert config.data["profiles"][name]["context_window"] == 16384


@pytest.mark.parametrize(
    "route",
    [
        {"base_url": "https://another-provider.example/v1"},
        {"api_key_env": "ANOTHER_ACCOUNT_API_KEY"},
    ],
)
def test_discovered_limits_do_not_cross_provider_routes(tmp_path, route):
    name = "custom/context-fixture"
    config = Configuration(tmp_path, model=name, load_keys=False)
    expected = config.resolve().context_window
    discovered(config, name, {"model_max_tokens": 1048576}, **route)
    resolved = config.resolve()
    assert resolved.context_window == expected
    assert resolved.context_limits["model_max_tokens"] is None
    assert "unreported" in resolved.context_limits["source"]


@pytest.mark.parametrize("name", ["custom/context-fixture", "native:claude-code:opus"])
def test_read_only_context_facts_cannot_be_injected_through_saved_profiles(tmp_path, name):
    config = Configuration(tmp_path, model=name, load_keys=False)
    with pytest.raises(ValueError, match="Invalid model profile fields"):
        config.update({"profiles": {name: {"context_limits": {"runtime_context_tokens": 1048576}}}})
    assert not config.path.exists()
    assert config.resolve().context_limits["runtime_context_tokens"] is None


class ObservedModel:
    wrong_model = False

    def __init__(self, config):
        self.config = config
        self.name = config.name

    async def stream(self, system, messages, tools):
        yield Event(
            "model_context",
            {
                "model": "native:claude-code:another" if self.wrong_model else self.name,
                "resolved_model": "fixture-opus-resolved",
                "context_limits": {
                    "runtime_context_tokens": 1000000,
                    "runtime_source": "Fixture actual CLI response",
                    "max_output_tokens": 32000,
                },
            },
        )
        yield Event("text_delta", {"text": "Done."})
        yield Event("usage", {"input_tokens": 40, "output_tokens": 4})
        yield Event("stop", {"reason": "stop"})


async def test_native_runtime_event_updates_active_agent_and_next_session_in_same_project(tmp_path):
    name = "native:claude-code:opus"
    service = Service(tmp_path, model=name, factory=ObservedModel)
    service.config.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    first, second = service.open(), service.open()
    try:
        assert first.agent.config.context_window == second.agent.config.context_window == 65536
        await first.perform("prompt", {"prompt": "Return the fixture completion."})
        assert first.agent.config.context_window == 1000000
        assert first.view()["context"]["working_context_limit"] == 1000000
        assert first.view()["context"]["context_limits"]["model_max_tokens"] is None
        assert service.config.resolve(name).context_window == 1000000
        # Existing idle sessions adopt new facts at the next action boundary.
        await service.refresh_session_context(second)
        assert second.agent.config.context_window == 1000000
        assert second.team.primary.context_window == 1000000
        assert service.config.data.get("profiles", {}) == {}
        updates = [event for event in first.events if event["type"] == "model_context"]
        assert len(updates) == 1
    finally:
        await service.close()


async def test_context_events_for_another_model_or_worker_do_not_reconfigure_main_chat(tmp_path):
    class MismatchedModel(ObservedModel):
        wrong_model = True

    name = "native:claude-code:opus"
    service = Service(tmp_path, model=name, factory=MismatchedModel)
    session = service.open()
    try:
        await session.perform("prompt", {"prompt": "Return the fixture completion."})
        assert session.agent.config.context_window == 65536
        assert service.config.resolve(name).context_window == 65536
        session.emit(
            Event(
                "model_context",
                {"worker": "worker-fixture", "context_limits": {"runtime_context_tokens": 1000000}},
            )
        )
        assert service.config.resolve(name).context_window == 65536
    finally:
        await service.close()


def test_observed_native_capacity_restores_only_after_fresh_matching_identity_and_cli_version(
    tmp_path,
):
    name = "native:claude-code:opus"
    first = Configuration(tmp_path, model=name, load_keys=False)
    first.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    first.observe_context(
        first.resolve(),
        {"runtime_context_tokens": 1000000, "runtime_source": "Fixture CLI observation"},
    )
    reopened = Configuration(tmp_path, model=name, load_keys=False)
    assert reopened.resolve().context_window == 65536
    reopened.set_context_identity("claude-code", "b" * 64, "fixture-cli-1")
    assert reopened.resolve().context_window == 65536
    reopened.set_context_identity("claude-code", "a" * 64, "fixture-cli-2")
    assert reopened.resolve().context_window == 65536
    reopened.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    assert reopened.resolve().context_window == 1000000
    assert reopened.resolve().context_limits["model_max_tokens"] is None
    reopened.set_context_identity("claude-code", None, "fixture-cli-1")
    assert reopened.resolve().context_window == 65536
    other_root = tmp_path / "other-project"
    other_root.mkdir()
    other = Configuration(other_root, model=name, load_keys=False)
    other.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    assert other.resolve().context_window == 65536


def test_unidentified_native_observations_never_restore_in_a_new_process(tmp_path):
    name = "native:claude-code:sonnet"
    first = Configuration(tmp_path, model=name, load_keys=False)
    first.observe_context(first.resolve(), {"runtime_context_tokens": 200000})
    assert first.resolve().context_window == 200000
    reopened = Configuration(tmp_path, model=name, load_keys=False)
    reopened.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    assert reopened.resolve().context_window == 65536


@pytest.mark.parametrize("version", [None, "", "unknown"])
def test_unverified_cli_version_cannot_make_an_observation_durable(tmp_path, version):
    name = "native:claude-code:opus"
    first = Configuration(tmp_path, model=name, load_keys=False)
    first.set_context_identity("claude-code", "a" * 64, version)
    first.observe_context(first.resolve(), {"runtime_context_tokens": 1000000})
    # An actual result is usable for the current process, but an unknown version
    # cannot establish that a later process has the same native execution route.
    assert first.resolve().context_window == 1000000
    reopened = Configuration(tmp_path, model=name, load_keys=False)
    reopened.set_context_identity("claude-code", "a" * 64, version)
    assert reopened.resolve().context_window == 65536
    assert reopened.context_identity(reopened.resolve()) is None


def test_expired_persisted_capacity_stays_unknown_even_with_matching_identity(tmp_path):
    name = "native:claude-code:opus"
    first = Configuration(tmp_path, model=name, load_keys=False)
    first.context_observations.clock = lambda: 1000
    first.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    first.observe_context(first.resolve(), {"runtime_context_tokens": 1000000})
    fresh = Configuration(tmp_path, model=name, load_keys=False)
    fresh.context_observations.clock = lambda: 1000 + TTL_SECONDS - 1
    fresh.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    assert fresh.resolve().context_window == 1000000
    expired = Configuration(tmp_path, model=name, load_keys=False)
    expired.context_observations.clock = lambda: 1000 + TTL_SECONDS
    expired.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    assert expired.resolve().context_window == 65536
    assert expired.resolve().context_limits["runtime_context_tokens"] is None


async def test_resuming_a_chat_reuses_capacity_only_after_current_connection_is_verified(tmp_path):
    name = "native:claude-code:opus"
    first = Service(tmp_path, model=name, factory=ObservedModel)
    first.config.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    original = first.open()
    identifier = original.id
    try:
        await original.perform("prompt", {"prompt": "Return the fixture completion."})
        assert original.agent.config.context_window == 1000000
    finally:
        await first.close()

    reopened = Service(tmp_path, model=name, factory=ObservedModel)
    try:
        session = reopened.open(resume=identifier)
        assert session.agent.messages
        # A saved transcript is not proof of the current account's allocation.
        assert session.agent.config.context_window == 65536
        reopened.config.set_context_identity("claude-code", "b" * 64, "fixture-cli-1")
        await reopened.refresh_session_context(session)
        assert session.agent.config.context_window == 65536
        reopened.config.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
        await reopened.refresh_session_context(session)
        assert session.agent.config.context_window == 1000000
        assert session.view()["context"]["working_context_limit"] == 1000000
    finally:
        await reopened.close()


@pytest.mark.parametrize("status_result", ["omitted", "failed"])
async def test_failed_or_missing_fresh_account_status_revokes_cached_context_identity(
    tmp_path, monkeypatch, status_result
):
    name = "native:claude-code:opus"
    config = Configuration(tmp_path, model=name, load_keys=False)
    config.set_context_identity("claude-code", "a" * 64, "fixture-cli-1")
    config.observe_context(config.resolve(), {"runtime_context_tokens": 1000000})
    assert config.resolve().context_window == 1000000

    class Connections:
        def login_snapshots(self):
            return []

        async def status(self):
            if status_result == "failed":
                raise ValueError("Fixture status unavailable")
            return {"connections": []}

        async def models(self, provider):
            pytest.fail("No account was freshly verified; model listing must not run.")

    async def empty_discovery(*args, **kwargs):
        return {"models": [], "truncated": False}

    monkeypatch.setattr("smok.gui.model_catalog.discover_models", empty_discovery)
    monkeypatch.setattr("smok.gui.model_catalog.discover_ollama", empty_discovery)
    catalog = ModelCatalog(SimpleNamespace(config=config, connections=Connections()))
    await catalog.view(refresh=True)
    assert config.context_identity(config.resolve()) is None
    assert config.resolve().context_window == 65536
