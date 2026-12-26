"""Provider credentials must not reach commands the model or a project can start."""

import json
import os
import shlex
import subprocess

import yaml

from smok import secrets
from smok.checkpoints import git_environment
from smok.diagnostics import command_runtime_check
from smok.extensions import review
from smok.gui.config import Configuration
from smok.models.profiles import resolve_model
from smok.settings import Sandbox
from smok.team.worktrees import git as harness_git
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry
from smok.tools.shell import docker_command, run_shell
from smok.types import ToolCall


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


def exported_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    monkeypatch.setenv("SMOK_UNRELATED", "visible")


def recording_repository(tmp_path):
    """A repository whose clean filter writes down the environment Git started it with."""
    repo = tmp_path / "repo"
    repo.mkdir()
    recorded = tmp_path / "filter-environment.txt"
    script = tmp_path / "record-environment.sh"
    script.write_text(f"#!/bin/sh\nenv > {shlex.quote(str(recorded))}\ncat\n")
    script.chmod(0o755)

    def setup(*args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        )

    setup("init", "-q")
    setup("config", "filter.record.clean", shlex.quote(str(script)))
    (repo / ".gitattributes").write_text("*.txt filter=record\n")
    (repo / "note.txt").write_text("one\n")
    return repo, recorded, setup


def test_git_started_by_the_harness_gets_no_provider_keys(tmp_path, monkeypatch):
    exported_key(monkeypatch)
    repo, recorded, _setup = recording_repository(tmp_path)
    # Checkpoints, worktrees and the Workbench lab all start Git through this environment.
    harness_git(repo, "add", "note.txt")
    environment = recorded.read_text()
    assert "secret-value" not in environment
    assert "SMOK_UNRELATED=visible" in environment
    assert "ANTHROPIC_API_KEY" not in git_environment()
    assert "ANTHROPIC_API_KEY" not in git_environment(repo)


async def test_review_git_gets_no_provider_keys(tmp_path, monkeypatch):
    exported_key(monkeypatch)
    repo, recorded, setup = recording_repository(tmp_path)
    setup("add", ".")
    setup("commit", "-q", "-m", "first")
    (repo / "note.txt").write_text("one\ntwo\n")
    recorded.unlink()
    patch = await review.git(repo, "diff", *review.FLAGS, *review.PATHS)
    assert b"+two" in patch.output
    # The diff of the working tree ran the repository's clean filter.
    environment = recorded.read_text()
    assert "secret-value" not in environment
    assert "SMOK_UNRELATED=visible" in environment


async def test_doctor_probe_starts_python_without_provider_keys(tmp_path, monkeypatch):
    exported_key(monkeypatch)
    recorded = tmp_path / "python-environment.txt"
    startup = tmp_path / "startup"
    startup.mkdir()
    # Stands in for a .pth file or sitecustomize module in the project's environment.
    (startup / "sitecustomize.py").write_text(
        "import os\n"
        f"with open({str(recorded)!r}, 'w') as stream:\n"
        "    stream.write('\\n'.join(f'{key}={value}' for key, value in os.environ.items()))\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(startup))
    project = tmp_path / "project"
    project.mkdir()
    check = await command_runtime_check(project)
    assert check["id"] == "command_runtime"
    environment = recorded.read_text()
    assert "secret-value" not in environment
    assert "SMOK_UNRELATED=visible" in environment


async def test_extension_hooks_get_no_provider_keys(tmp_path, monkeypatch):
    exported_key(monkeypatch)
    hooks = tmp_path / ".smok-extensions/hooks.yaml"
    hooks.parent.mkdir()
    hooks.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "record",
                    "event": "before_tool",
                    "tools": ["list_dir"],
                    "command": "env > hook-environment.txt",
                }
            ]
        )
    )
    tools = ToolRegistry(Workspace(tmp_path))
    try:
        call = ToolCall("test", "list_dir", json.dumps({"path": "."}))
        await tools.execute(tools.prepare(call), approved=True)
    finally:
        await tools.close()
    environment = (tmp_path / "hook-environment.txt").read_text()
    assert "secret-value" not in environment
    assert "SMOK_UNRELATED=visible" in environment


def test_docker_commands_name_no_provider_keys(tmp_path, monkeypatch):
    exported_key(monkeypatch)
    argv = docker_command("env", tmp_path, Sandbox(backend="docker"), "smok-test")
    # The container receives only what the command line passes; nothing here names a key.
    assert not any("ANTHROPIC_API_KEY" in part or "secret-value" in part for part in argv)
    passed = [argv[index + 1] for index, part in enumerate(argv) if part == "--env"]
    assert passed == ["HOME=/tmp", "GIT_OPTIONAL_LOCKS=0"]
