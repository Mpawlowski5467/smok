"""Connected accounts resolve through the same durable configuration as API models."""

from dataclasses import asdict

import pytest

from smok.gui.config import Configuration
from smok.models import create_adapter
from smok.models.native_cli import NativeCLIAdapter
from smok.models.profiles import resolve_model


@pytest.mark.parametrize("name", ["native:codex:gpt-test", "native:claude-code:sonnet"])
def test_native_resolution_and_factory_do_not_read_keys(name, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-native-auth")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-native-auth")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unrelated.example/v1")
    config = resolve_model(name)
    assert config.name == name and config.model == name.split(":", 2)[2]
    assert config.adapter == "native_cli" and not config.local
    assert config.api_key() is None and config.api_key_env == ""
    assert config.vision and not config.prices
    assert isinstance(create_adapter(config), NativeCLIAdapter)


@pytest.mark.parametrize(
    "name",
    [
        "native:other:model",
        "native:codex:",
        "native:codex:--help",
        "native:claude-code:model\nsecret",
        "native:codex:" + "x" * 200,
    ],
)
def test_invalid_native_names_fail_before_execution(name):
    with pytest.raises(ValueError, match="connected account model"):
        resolve_model(name)


@pytest.mark.parametrize(
    "override",
    [
        {"base_url": "https://redirect.example"},
        {"api_key_env": "OPENAI_API_KEY"},
        {"adapter": "openai_compat"},
        {"local": True},
        {"prices": {"input": 0}},
        {"reasoning_effort": "high"},
        {"prompt_cache": True},
        {"unknown": 4},
    ],
)
def test_native_profiles_cannot_override_transport_auth_or_unimplemented_controls(override):
    with pytest.raises(ValueError, match="cannot override"):
        resolve_model("native:codex:test", overrides={"models": {"native:codex:test": override}})


def test_native_default_and_context_tuning_survive_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("SMOK_MODEL", raising=False)
    name = "native:claude-code:sonnet"
    config = Configuration(tmp_path, load_keys=False)
    config.update({"default_model": name, "profiles": {name: {"repo_map_tokens": 800}}})
    reopened = Configuration(tmp_path, load_keys=False)
    assert reopened.resolve().name == name
    assert reopened.resolve().repo_map_tokens == 800
    assert all(secret["name"] for secret in reopened.view()["secrets"])
    # Settings exports complete profiles; matching immutable fields remain valid.
    profile = asdict(reopened.resolve())
    profile.pop("name")
    profile.pop("model")
    profile.pop("context_limits")  # Discovery metadata is read-only, never a saved override.
    profile.pop("context_identity")
    reopened.update({"profiles": {name: profile}})
    assert reopened.resolve().name == name


def test_native_endpoint_override_is_not_silently_accepted():
    with pytest.raises(ValueError, match="endpoint override"):
        resolve_model("native:codex:test", base_url="http://localhost:8000/v1")


def test_account_switch_does_not_inherit_local_launch_endpoint(tmp_path):
    config = Configuration(
        tmp_path, model="ollama/local", base_url="http://localhost:9000/v1", load_keys=False
    )
    assert config.resolve().base_url == "http://localhost:9000/v1"
    account = config.resolve("native:codex:test")
    assert account.adapter == "native_cli" and account.base_url == "native://codex"
    with pytest.raises(ValueError, match="endpoint override"):
        config.resolve("native:codex:test", base_url="http://localhost:1234/v1")
    config.update({"default_model": "native:claude-code:sonnet"})
    assert config.view()["default_model"] == "native:claude-code:sonnet"


async def test_native_diagnostics_check_auth_without_http_or_generation(monkeypatch):
    from smok.diagnostics import probe_model

    calls = []

    async def preflight(self, root):
        assert root.is_dir()
        calls.append(self.name)

    monkeypatch.setattr(NativeCLIAdapter, "_preflight", preflight)
    result = await probe_model(resolve_model("native:codex:test"), None)
    assert result["status"] == "ok"
    assert calls == ["native:codex:test"]
    assert "not been tested" in result["detail"]
