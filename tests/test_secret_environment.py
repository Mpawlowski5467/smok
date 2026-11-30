"""Provider credentials must not reach commands the model or a project can start."""

import os

from smok import secrets
from smok.gui.config import Configuration
from smok.models.profiles import resolve_model
from smok.settings import Sandbox
from smok.tools.shell import run_shell


async def test_shell_commands_do_not_inherit_provider_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret-value")
    monkeypatch.setenv("SMOK_UNRELATED", "visible")
    output = await run_shell("env", tmp_path, sandbox=Sandbox())
    assert "secret-value" not in output
    assert "SMOK_UNRELATED=visible" in output


async def test_explicit_environment_is_scrubbed_too(tmp_path):
    output = await run_shell(
        "env",
        tmp_path,
        sandbox=Sandbox(),
        environment={"PATH": os.environ["PATH"], "OPENROUTER_API_KEY": "sk-or-secret-value"},
    )
    assert "secret-value" not in output


def test_custom_profile_key_names_are_protected(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    resolve_model("anthropic/claude-test")
    assert "ANTHROPIC_API_KEY" in secrets.protected_names()
    assert "ANTHROPIC_API_KEY" not in secrets.child_environment()


async def test_saved_gui_keys_stay_out_of_commands_and_child_servers(tmp_path, monkeypatch):
    monkeypatch.delenv("SMOK_FIXTURE_ONLY_KEY", raising=False)
    monkeypatch.setattr(secrets, "_originals", {})
    monkeypatch.setattr(secrets, "_protected", set())
    store = Configuration(tmp_path, load_keys=False)
    store.apply_keys({"SMOK_FIXTURE_ONLY_KEY": "saved-secret-value"})
    try:
        # Adapters in this process still read the key.
        assert os.environ["SMOK_FIXTURE_ONLY_KEY"] == "saved-secret-value"
        assert "saved-secret-value" not in await run_shell("env", tmp_path, sandbox=Sandbox())
        assert "SMOK_FIXTURE_ONLY_KEY" not in secrets.launch_environment()
    finally:
        store.apply_keys({})
    assert "SMOK_FIXTURE_ONLY_KEY" not in os.environ


def test_launch_environment_restores_a_key_the_user_exported(tmp_path, monkeypatch):
    monkeypatch.setenv("SMOK_FIXTURE_ONLY_KEY", "from-user-shell")
    monkeypatch.setattr(secrets, "_originals", {})
    monkeypatch.setattr(secrets, "_protected", set())
    store = Configuration(tmp_path, load_keys=False)
    store.apply_keys({"SMOK_FIXTURE_ONLY_KEY": "saved-secret-value"})
    try:
        assert secrets.launch_environment()["SMOK_FIXTURE_ONLY_KEY"] == "from-user-shell"
    finally:
        store.apply_keys({})
