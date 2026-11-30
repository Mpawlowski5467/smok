import asyncio
import json
import os
import shlex
import sys

import pytest

from smok import python_runtime as runtime
from smok.evidence import file_signature
from smok.permissions import PermissionPolicy, allow
from smok.process import ProcessResult, capture
from smok.settings import ProjectSettings, Sandbox
from smok.team.worktrees import git, snapshot
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import ToolCall
from smok.workbench.lab import Lab


async def make_venv(root):
    result = await capture(
        [sys.executable, "-S", "-m", "venv", "--without-pip", ".venv"], root, seconds=10
    )
    assert result.code == 0, result.output


def command(code):
    return "python3 -B -c " + shlex.quote(code)


def prepare(registry, value):
    return registry.prepare(ToolCall("runtime", "run_shell", json.dumps({"command": value})))


def test_status_does_not_create_or_select_environment(tmp_path):
    observed = runtime.status(tmp_path)
    assert observed["can_create"] and not observed["selected"]
    assert not (tmp_path / ".venv").exists()
    assert runtime.command_environment(ProjectSettings(tmp_path)) is None
    with pytest.raises(ValueError, match="python_environment"):
        ProjectSettings(tmp_path, data={"python_environment": "/another/project"})


async def test_existing_environment_is_explicit_preserves_other_settings_and_reset(tmp_path):
    await make_venv(tmp_path)
    settings = ProjectSettings(tmp_path)
    settings.set_permissions("auto-edit")
    assert not runtime.status(tmp_path)["selected"]
    selected = await runtime.enable(tmp_path)
    assert selected["selected"] and selected["available"]
    assert ProjectSettings(tmp_path).permission_mode == "auto-edit"
    # A pre-existing settings client saves another preference without losing selection.
    settings.set_permissions("ask")
    assert ProjectSettings(tmp_path).python_environment == ".venv"
    reset = runtime.disable(tmp_path)
    assert not reset["selected"] and reset["available"]
    assert (tmp_path / ".venv/bin/python3").exists()
    assert runtime.command_environment(ProjectSettings(tmp_path)) is None


async def test_create_is_bounded_offline_and_failure_does_not_select(tmp_path, monkeypatch):
    seen = []

    async def fail(argv, root, **options):
        seen.append((argv, root, options))
        return ProcessResult(-9, b"", False, True)

    monkeypatch.setattr(runtime.shutil, "which", lambda _: "/python/base")
    monkeypatch.setattr(runtime, "capture", fail)
    with pytest.raises(ValueError, match="timed out.*partial .venv"):
        await runtime.enable(tmp_path)
    argv, root, options = seen[0]
    assert argv == ["/python/base", "-I", "-S", "-m", "venv", ".venv"]
    assert root == tmp_path and options["seconds"] == 30
    assert not runtime.status(tmp_path)["selected"]
    assert (tmp_path / ".venv").is_dir()
    with pytest.raises(ValueError, match="not a Python environment"):
        await runtime.enable(tmp_path)
    assert len(seen) == 1


async def test_cancelled_creation_preserves_files_without_selecting(tmp_path, monkeypatch):
    started = asyncio.Event()

    async def blocked(*_args, **_options):
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(runtime, "capture", blocked)
    task = asyncio.create_task(runtime.enable(tmp_path))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (tmp_path / ".venv").is_dir()
    assert not runtime.status(tmp_path)["selected"]


async def test_creation_builds_a_usable_isolated_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda _: sys.executable)
    result = await runtime.enable(tmp_path)
    assert result["selected"] and result["available"]
    probe = await capture(
        [result["interpreter"], "-c", "import sys; print(sys.prefix); import pip"],
        tmp_path,
        seconds=5,
        env=runtime.command_environment(ProjectSettings(tmp_path)),
    )
    assert probe.code == 0 and str(tmp_path / ".venv").encode() in probe.output


async def test_creation_does_not_execute_workspace_venv_module(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda _: sys.executable)
    marker = tmp_path / "unexpected-module.txt"
    (tmp_path / "venv.py").write_text(
        "from pathlib import Path\n"
        "Path('unexpected-module.txt').write_text('workspace module executed')\n"
    )
    try:
        result = await runtime.enable(tmp_path)
    except ValueError:
        result = None
    assert not marker.exists(), "Environment setup executed the workspace's venv.py"
    assert result and result["selected"] and result["available"]


def test_malformed_configuration_reports_controlled_message(tmp_path):
    directory = tmp_path / ".venv"
    directory.mkdir()
    (directory / "pyvenv.cfg").write_bytes(b"private-value\xff")
    result = runtime.status(tmp_path)
    assert not result["available"]
    assert "UTF-8" in result["detail"] and "private-value" not in result["detail"]


def test_team_snapshot_excludes_tracked_and_untracked_venv_without_touching_index(tmp_path):
    git(tmp_path, "init", "--quiet", "--template=")
    (tmp_path / "app.py").write_text("print('project')\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv/tracked.txt").write_text("not project source")
    git(tmp_path, "add", "--", "app.py", ".venv/tracked.txt")
    git(
        tmp_path,
        "-c",
        "user.name=Audit",
        "-c",
        "user.email=audit@localhost",
        "commit",
        "-qm",
        "seed",
    )
    (tmp_path / ".venv/untracked.txt").write_text("also not source")
    before = git(tmp_path, "ls-files", "--stage", "-z")
    commit, _ = snapshot(tmp_path)
    names = git(tmp_path, "ls-tree", "-rz", "--name-only", commit).split(b"\0")
    assert b"app.py" in names
    assert not any(name.startswith(b".venv/") for name in names)
    assert git(tmp_path, "ls-files", "--stage", "-z") == before


async def test_existing_files_and_global_site_environment_are_never_overwritten(tmp_path):
    existing = tmp_path / ".venv"
    existing.mkdir()
    (existing / "keep.txt").write_text("important")
    with pytest.raises(ValueError, match="not a Python environment"):
        await runtime.enable(tmp_path)
    configuration = existing / "pyvenv.cfg"
    configuration.write_text("include-system-site-packages = true\n")
    with pytest.raises(ValueError, match="includes global packages"):
        await runtime.enable(tmp_path)
    assert (existing / "keep.txt").read_text() == "important"
    assert configuration.read_text() == "include-system-site-packages = true\n"


async def test_symlinked_environment_directory_is_not_selected(tmp_path):
    target = tmp_path / "outside"
    target.mkdir()
    (tmp_path / ".venv").symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="real directory"):
        await runtime.enable(tmp_path)
    assert not runtime.status(tmp_path)["selected"]


async def test_host_shell_uses_project_python_and_leaves_other_workspace_unchanged(
    tmp_path, monkeypatch
):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    await make_venv(first)
    await runtime.enable(first)
    monkeypatch.setenv("PYTHONPATH", "/unrelated/global/search")
    monkeypatch.setenv("PYTHONHOME", "/unrelated/global/home")
    settings = ProjectSettings(first)
    environment = runtime.command_environment(settings)
    assert "PYTHONHOME" not in environment and "PYTHONPATH" not in environment
    assert os.environ["PYTHONHOME"] == "/unrelated/global/home"
    assert runtime.command_environment(ProjectSettings(second)) is None
    registry = ToolRegistry(Workspace(first))
    try:
        output = await registry.execute(
            prepare(registry, command("import sys; print(sys.prefix)")), approved=True
        )
        assert str(first / ".venv") in output
        assert registry.shell_evidence[0]["file_evidence"]["stable"]
    finally:
        await registry.close()


async def test_selection_changes_approval_scope_and_evidence(tmp_path):
    await make_venv(tmp_path)
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        original = prepare(registry, "printf ready")
        before = file_signature(tmp_path)
        await runtime.enable(tmp_path)
        registry.settings = ProjectSettings(tmp_path)
        with pytest.raises(ToolError, match="Project Python changed"):
            await registry.execute(original, approved=True)
        isolated = prepare(registry, "printf ready")
        assert isolated.extension_context["python_environment"]["path"] == str(tmp_path / ".venv")
        assert isolated.approval_key and file_signature(tmp_path) != before
        policy = PermissionPolicy(registry.settings)
        policy.remember(isolated)
        assert policy.allowed(isolated)
        configuration = tmp_path / ".venv/pyvenv.cfg"
        configuration.write_text(configuration.read_text() + "# changed\n")
        with pytest.raises(ToolError, match="Project Python changed"):
            await registry.execute(isolated, approved=True)
        assert not policy.allowed(prepare(registry, "printf ready"))
    finally:
        await registry.close()


async def test_selected_missing_interpreter_fails_closed_docker_unchanged(tmp_path):
    await make_venv(tmp_path)
    await runtime.enable(tmp_path)
    executable = tmp_path / ".venv/bin/python3"
    executable.unlink()
    settings = ProjectSettings(tmp_path)
    with pytest.raises(ValueError, match="no fallback"):
        runtime.command_environment(settings)
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        with pytest.raises(ToolError, match="no fallback"):
            prepare(registry, "printf ready")
    finally:
        await registry.close()
    settings.sandbox = Sandbox(backend="docker")
    assert runtime.command_environment(settings) is None
    assert runtime.runtime_context(settings) is None


async def test_lab_copy_and_background_job_use_origin_project_environment(tmp_path):
    await make_venv(tmp_path)
    await runtime.enable(tmp_path)
    (tmp_path / "source.txt").write_text("fixture")
    code = "import sys; print(sys.prefix)"
    result = await Lab(tmp_path).run(
        "hypotheses",
        {
            "command": command(code),
            "hypotheses": [
                {
                    "title": "Project Python",
                    "expect": {"exit_code": 0, "contains": str(tmp_path / ".venv")},
                },
                {"title": "Wrong runtime", "expect": {"exit_code": 1}},
            ],
        },
        allow,
    )
    assert result["status"] == "measured"
    assert result["result"]["ok"]
    assert str(tmp_path / ".venv") in result["result"]["output"]
    registry = ToolRegistry(Workspace(tmp_path))
    try:
        value = json.loads(await registry.jobs.start(command(code)))
        job = registry.jobs.get(value["id"])
        await asyncio.wait_for(job["task"], 5)
        assert str(tmp_path / ".venv") in job["output"].decode()
        assert job["exit_code"] == 0
    finally:
        await registry.close()


async def test_worker_runtime_inheritance_uses_original_venv(tmp_path):
    origin, worker = tmp_path / "origin", tmp_path / "worker"
    origin.mkdir()
    worker.mkdir()
    await make_venv(origin)
    await runtime.enable(origin)
    settings = ProjectSettings(worker)
    runtime.inherit_runtime(settings, ProjectSettings(origin))
    registry = ToolRegistry(Workspace(worker), settings=settings)
    try:
        output = await registry.execute(
            prepare(registry, command("import sys; print(sys.prefix)")), approved=True
        )
        assert str(origin / ".venv") in output
        assert not (worker / ".venv").exists()
    finally:
        await registry.close()
