"""One transparent reconnect and repeat for user-listed read-only MCP tools, never for others."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_phase4_extensions import prepare

from smok.extensions import mcp as module
from smok.extensions.mcp import Disconnected
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry

FLAKY = Path(__file__).parent / "fixtures/mcp_flaky_server.py"
OBJECT = {"type": "object", "properties": {}}
ANSWER = SimpleNamespace(content=[], is_error=False, structured_content={"rows": 3})
FAILED = SimpleNamespace(content=[], is_error=True, structured_content={"error": "no rows"})


class Script:
    """Scripted transport: each call pops one outcome; failures close like the real client."""

    def __init__(self, monkeypatch, outcomes, discoveries=None):
        self.outcomes, self.connections, self.calls = list(outcomes), [], []
        self.discoveries = discoveries or []
        script = self

        class Connection:
            def __init__(self, root, config):
                self.config = json.loads(json.dumps(config))
                self.task = SimpleNamespace(done=lambda: self.closed)
                self.closed = False
                script.connections.append(self)

            async def start(self):
                if script.discoveries:
                    return script.discoveries.pop(0)
                return [
                    SimpleNamespace(name="lookup", description="Read rows", input_schema=OBJECT),
                    SimpleNamespace(name="store", description="Write rows", input_schema=OBJECT),
                ]

            async def call(self, tool, arguments):
                script.calls.append(tool)
                outcome = script.outcomes.pop(0)
                if isinstance(outcome, BaseException):
                    self.closed = True
                    raise outcome
                return outcome

            async def close(self):
                self.closed = True

        monkeypatch.setattr(module, "Connection", Connection)


async def connected(root, config=None):
    path = root / ".smok"
    path.mkdir(exist_ok=True)
    config = config or {"command": "server", "read_only": ["lookup"]}
    (path / "settings.json").write_text(json.dumps({"mcp_servers": {"data": config}}))
    tools = ToolRegistry(Workspace(root))
    await tools.execute(prepare(tools, "mcp_connect", server="data"), approved=True)
    return tools


def exported(tools, original):
    return next(key for key, value in tools.extensions.mcp.tools.items() if value[1] == original)


@pytest.mark.parametrize("failure", [TimeoutError(), Disconnected("MCP connection failed.")])
async def test_read_only_call_reconnects_once_and_repeats(tmp_path, monkeypatch, failure):
    script = Script(monkeypatch, [failure, ANSWER])
    tools = await connected(tmp_path)
    lookup = exported(tools, "lookup")
    names = [spec.name for spec in tools.extensions.mcp.specs("build")]
    result = json.loads(await tools.execute(prepare(tools, lookup), approved=True))
    assert result["structured_content"] == {"rows": 3}
    assert "repeated once after an automatic reconnect" in result["connection"]
    assert script.calls == ["lookup", "lookup"] and len(script.connections) == 2
    assert script.connections[0].closed and not script.connections[1].closed
    # The model keeps exactly the tools it had; later calls use the new connection.
    assert [spec.name for spec in tools.extensions.mcp.specs("build")] == names
    script.outcomes.append(ANSWER)
    plain = json.loads(await tools.execute(prepare(tools, lookup), approved=True))
    assert "connection" not in plain and len(script.connections) == 2
    await tools.close()


@pytest.mark.parametrize("failure", [TimeoutError(), Disconnected("MCP connection failed.")])
async def test_tool_that_may_have_side_effects_is_never_repeated(tmp_path, monkeypatch, failure):
    script = Script(monkeypatch, [failure, ANSWER])
    tools = await connected(tmp_path)
    with pytest.raises(ToolError, match="timed out; the action may have|MCP connection failed"):
        await tools.execute(prepare(tools, exported(tools, "store")), approved=True)
    assert script.calls == ["store"] and len(script.connections) == 1
    assert not tools.extensions.mcp.specs("build") and not tools.extensions.mcp.connections
    await tools.close()


async def test_second_failure_stops_after_exactly_one_repeat(tmp_path, monkeypatch):
    script = Script(monkeypatch, [TimeoutError(), TimeoutError(), ANSWER])
    tools = await connected(tmp_path)
    with pytest.raises(ToolError, match="failed again after one automatic reconnect"):
        await tools.execute(prepare(tools, exported(tools, "lookup")), approved=True)
    assert script.calls == ["lookup", "lookup"] and len(script.connections) == 2
    assert not tools.extensions.mcp.specs("build") and not tools.extensions.mcp.connections
    await tools.close()


async def test_error_result_from_a_read_only_tool_is_not_a_connection_failure(
    tmp_path, monkeypatch
):
    script = Script(monkeypatch, [FAILED])
    tools = await connected(tmp_path)
    with pytest.raises(ToolError, match="no rows"):
        await tools.execute(prepare(tools, exported(tools, "lookup")), approved=True)
    assert script.calls == ["lookup"] and len(script.connections) == 1
    assert tools.extensions.mcp.live("data")
    await tools.close()


async def test_changed_configuration_is_not_reconnected_without_approval(tmp_path, monkeypatch):
    script = Script(monkeypatch, [TimeoutError(), ANSWER])
    tools = await connected(tmp_path)
    request = prepare(tools, exported(tools, "lookup"))
    # The approved connection ran "server"; a different argv needs its own mcp_connect approval.
    tools.extensions.mcp.configs["data"]["args"] = ["--other"]
    with pytest.raises(ToolError, match="configuration or tools changed"):
        await tools.extensions.mcp.execute(request.call.name, request.arguments)
    assert script.calls == ["lookup"] and len(script.connections) == 1
    assert "args" not in script.connections[0].config
    assert not tools.extensions.mcp.connections
    # Connecting to the new configuration remains an explicit, separately approved action.
    with pytest.raises(ToolError, match="Permission denied"):
        await tools.execute(prepare(tools, "mcp_connect", server="data"))
    await tools.close()


async def test_changed_tool_schema_after_reconnect_is_not_called(tmp_path, monkeypatch):
    def tools_with(schema):
        return [SimpleNamespace(name="lookup", description="Read rows", input_schema=schema)]

    wider = {"type": "object", "properties": {"delete": {"type": "boolean"}}}
    script = Script(monkeypatch, [TimeoutError(), ANSWER], [tools_with(OBJECT), tools_with(wider)])
    tools = await connected(tmp_path)
    with pytest.raises(ToolError, match="configuration or tools changed"):
        await tools.execute(prepare(tools, exported(tools, "lookup")), approved=True)
    assert script.calls == ["lookup"] and len(script.connections) == 2
    assert all(connection.closed for connection in script.connections)
    assert not tools.extensions.mcp.specs("build")
    await tools.close()


async def test_failed_reconnect_reports_and_leaves_the_server_disconnected(tmp_path, monkeypatch):
    script = Script(monkeypatch, [TimeoutError()])
    tools = await connected(tmp_path)
    request = prepare(tools, exported(tools, "lookup"))

    async def refuse():
        raise ToolError("Missing MCP environment variable: TOKEN")

    original = module.Connection.start
    monkeypatch.setattr(module.Connection, "start", lambda self: refuse())
    with pytest.raises(ToolError, match="automatic reconnect failed: Missing MCP environment"):
        await tools.execute(request, approved=True)
    monkeypatch.setattr(module.Connection, "start", original)
    assert script.calls == ["lookup"] and not tools.extensions.mcp.connections
    await tools.close()


async def test_real_server_recovers_a_hung_read_only_call(tmp_path):
    config = {
        "command": sys.executable,
        "args": [str(FLAKY)],
        "timeout_seconds": 3,
        "read_only": ["lookup", "crash"],
    }
    tools = await connected(tmp_path, config)
    try:
        for original in ("lookup", "crash"):
            marker = original + ".attempts"
            request = prepare(tools, exported(tools, original), marker=marker)
            result = json.loads(await tools.execute(request, approved=True))
            assert "recovered" in json.dumps(result["content"])
            assert "automatic reconnect" in result["connection"]
            first, second = (tmp_path / marker).read_text().split()
            assert first != second  # a new server process answered the single repeat
        assert tools.extensions.mcp.live("data")
    finally:
        await tools.close()


async def test_real_server_does_not_repeat_an_unlisted_tool(tmp_path):
    config = {"command": sys.executable, "args": [str(FLAKY)], "timeout_seconds": 3}
    tools = await connected(tmp_path, config)
    try:
        request = prepare(tools, exported(tools, "crash"), marker="crash.attempts")
        with pytest.raises(ToolError, match="may have completed"):
            await tools.execute(request, approved=True)
        assert len((tmp_path / "crash.attempts").read_text().split()) == 1
        assert not tools.extensions.mcp.specs("build")
    finally:
        await tools.close()
