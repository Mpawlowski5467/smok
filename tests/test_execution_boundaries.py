import asyncio
import contextlib
import json
import os
import signal
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from smok.lsp import LSPClient
from smok.permissions import PermissionPolicy
from smok.process import terminate_process_group
from smok.repo_map import RepoMap
from smok.settings import DEFAULT_LSP, Sandbox
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.tools.search import Search
from smok.types import ToolCall


def process_dead(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    status = Path(f"/proc/{pid}/stat")
    try:
        return status.read_text().split(") ", 1)[1].startswith("Z")
    except FileNotFoundError:
        return False


@pytest.mark.parametrize("alias", [".SMOK", ".SmOk", ".GIT", ".Git"])
async def test_metadata_aliases_are_reserved_for_reads_writes_search_and_listing(tmp_path, alias):
    directory = tmp_path / alias
    directory.mkdir()
    (directory / "private.py").write_text("private_marker = 1\n")
    workspace = Workspace(tmp_path)
    name = f"{alias}/private.py"
    with pytest.raises(ToolError, match="metadata"):
        workspace.read_file(name)
    with pytest.raises(ToolError, match="metadata"):
        workspace.prepare_write(name, "modified")
    search = Search(workspace)
    with pytest.raises(ToolError, match="metadata"):
        await search.grep("private_marker", name)
    assert "private_marker" not in await search.grep("private_marker")
    assert "private.py" not in await search.glob("**/*")
    assert alias not in workspace.list_dir()
    assert "private.py" not in await RepoMap(workspace).build()
    assert (directory / "private.py").read_text() == "private_marker = 1\n"


async def test_repo_map_prioritizes_query_and_focus_before_parse_cap(tmp_path):
    for index in range(501):
        (tmp_path / f"a{index:04}.py").write_text("def unrelated(): pass\n")
    (tmp_path / "z_payments.py").write_text("def invoice_total(): pass\n")
    (tmp_path / "z_focus.py").write_text("def selected_symbol(): pass\n")
    mapping = RepoMap(Workspace(tmp_path))
    text = await mapping.build("payments", max_chars=1000, focus=["z_focus.py"])
    assert "z_focus.py" in text and "z_payments.py" in text
    assert "Discovery capped" in text


async def test_lsp_close_kills_descendant_after_leader_exits(tmp_path):
    marker = tmp_path / "child.pid"
    # Child stdio is detached so the leader's wait can finish before cleanup.
    program = (
        "import subprocess, sys; from pathlib import Path; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        "Path(sys.argv[1]).write_text(str(p.pid))"
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", program, str(marker), start_new_session=True
    )
    client = LSPClient(Workspace(tmp_path), DEFAULT_LSP)
    client.process = process
    try:
        await asyncio.wait_for(process.wait(), 5)
        child = int(marker.read_text())
        os.kill(child, 0)
        assert not client.running
        await client.close()
        # Linux can briefly expose an adopted zombie. Inspect its state rather
        # than mistaking an already-dead child for a live process.
        async with asyncio.timeout(5):
            while not await asyncio.to_thread(process_dead, child):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        await client.close()
    finally:
        await terminate_process_group(process)
        if marker.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(marker.read_text()), signal.SIGKILL)


async def test_shell_grants_bind_execution_settings_and_recheck_pending_actions(tmp_path):
    tools = ToolRegistry(Workspace(tmp_path))
    policy = PermissionPolicy(tools.settings)
    call = ToolCall("shell", "run_shell", json.dumps({"command": "true"}))
    try:
        tools.sandbox = Sandbox(backend="docker")
        original = tools.prepare(call)
        policy.remember(original)
        assert policy.allowed(original)
        for sandbox in (
            Sandbox(),
            Sandbox(backend="docker", network=True),
            Sandbox(backend="docker", image="alpine:3"),
        ):
            tools.sandbox = sandbox
            assert not policy.allowed(tools.prepare(call))
            with pytest.raises(ToolError, match="configuration changed"):
                await tools.execute(original, approved=True)
        tools.settings.rules = [{"tool": "run_shell", "command": "true", "match": "exact"}]
        assert not policy.allowed(tools.prepare(call))
        tools.sandbox = Sandbox()
        assert not policy.allowed(tools.prepare(call))
        tools.sandbox = replace(tools.sandbox, backend="docker")
        assert not policy.allowed(tools.prepare(call))
    finally:
        await tools.close()
