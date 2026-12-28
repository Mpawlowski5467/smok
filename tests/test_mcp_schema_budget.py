"""MCP tool specs are allowlisted per server and bounded in total; omissions are explicit."""

import json
from types import SimpleNamespace

import pytest
from test_phase4_extensions import prepare

from smok.extensions import mcp as module
from smok.extensions.mcp import MCP, SCHEMA_BUDGET, configurations, spec_size
from smok.permissions import PermissionPolicy
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry

OBJECT = {"type": "object", "properties": {}}


def tool(name, padding=0, schema=None):
    return SimpleNamespace(name=name, description="d" * padding, input_schema=schema or OBJECT)


class Servers:
    """Scripted discovery in place of real transports: sizes are exact and nothing starts."""

    def __init__(self, monkeypatch, tools):
        self.tools = tools
        script = self

        class Connection:
            def __init__(self, root, config):
                self.key = config["command"]
                self.task = SimpleNamespace(done=lambda: self.closed)
                self.closed = False

            async def start(self):
                return script.tools[self.key]

            async def close(self):
                self.closed = True

        monkeypatch.setattr(module, "Connection", Connection)


def registry(root, servers, mode="build", **settings):
    path = root / ".smok"
    path.mkdir(exist_ok=True)
    (path / "settings.json").write_text(
        json.dumps({"mcp_servers": {k: {"command": k, **v} for k, v in servers.items()}} | settings)
    )
    return ToolRegistry(Workspace(root), mode=mode)


async def connect(tools, server):
    request = prepare(tools, "mcp_connect", server=server)
    return json.loads(await tools.execute(request, approved=True))


def originals(tools, mode="build"):
    mcp = tools.extensions.mcp
    return [mcp.tools[spec.name][1] for spec in mcp.specs(mode)]


async def test_enabled_tools_exposes_only_listed_tools_and_skips_the_rest(tmp_path, monkeypatch):
    # The unlisted tool's schema would otherwise fail the whole connection.
    Servers(monkeypatch, {"a": [tool("keep"), tool("bad", schema={"type": "array"}), tool("also")]})
    tools = registry(tmp_path, {"a": {"enabled_tools": ["keep", "also", "typo"]}})
    report = await connect(tools, "a")
    assert [row["original_name"] for row in report["tools"]] == ["keep", "also"]
    assert report["disabled_tools"] == 1 and report["unknown_enabled_tools"] == ["typo"]
    assert originals(tools) == ["keep", "also"]
    assert {s.name for s in tools.specs} >= {s.name for s in tools.extensions.mcp.specs("build")}
    row = tools.extensions.listing()["mcp_servers"][0]
    assert row["enabled_tools"] == ["keep", "also", "typo"] and row["tools"] == 2
    # The allowlist is user configuration, not prompt text repeated in every request.
    assert "typo" not in tools.extensions.prompt()
    await tools.close()


async def test_absent_enabled_tools_keeps_every_tool_and_rejects_an_invalid_schema(
    tmp_path, monkeypatch
):
    Servers(monkeypatch, {"a": [tool("one"), tool("two")], "b": [tool("bad", schema={"type": 1})]})
    tools = registry(tmp_path, {"a": {}, "b": {}})
    report = await connect(tools, "a")
    assert originals(tools) == ["one", "two"] and "disabled_tools" not in report
    with pytest.raises(ToolError, match="invalid tool schema"):
        await connect(tools, "b")
    await tools.close()


async def test_changing_enabled_tools_needs_a_new_connection_approval(tmp_path, monkeypatch):
    Servers(monkeypatch, {"a": [tool("one")]})
    tools = registry(tmp_path, {"a": {"enabled_tools": ["one"]}})
    policy = PermissionPolicy(tools.settings)
    policy.remember(prepare(tools, "mcp_connect", server="a"))
    assert policy.allowed(prepare(tools, "mcp_connect", server="a"))
    tools.extensions.mcp.configs["a"]["enabled_tools"].append("two")
    assert not policy.allowed(prepare(tools, "mcp_connect", server="a"))


@pytest.mark.parametrize(
    "data",
    [
        {"mcp_servers": {"a": {"command": "x", "enabled_tools": "one"}}},
        {"mcp_servers": {"a": {"command": "x", "enabled_tools": ["one", 2]}}},
        {"mcp_servers": {"a": {"command": "x", "enabled_tools": [""]}}},
        {"mcp_servers": {"a": {"command": "x", "enabled_tools": ["t"] * 201}}},
        {"mcp_schema_budget": 999},
        {"mcp_schema_budget": 1_000_001},
        {"mcp_schema_budget": True},
        {"mcp_schema_budget": "24000"},
    ],
)
def test_invalid_allowlists_and_budgets_are_rejected(data, tmp_path):
    with pytest.raises(ToolError):
        configurations(data)
    with pytest.raises(ToolError):
        MCP(tmp_path, data)


def test_budget_defaults_and_is_configurable_per_project(tmp_path):
    assert MCP(tmp_path, {}).budget == SCHEMA_BUDGET == 24_000
    assert MCP(tmp_path, {"mcp_schema_budget": 5000}).budget == 5000
    assert configurations({"mcp_servers": {"a": {"command": "x", "enabled_tools": []}}})


async def test_budget_omits_tools_in_stable_order_and_says_so(tmp_path, monkeypatch):
    # A padded spec is 409 characters and a bare one 126, so 1100 holds two padded ones.
    servers = {
        "a": [tool("a1", 300), tool("a2", 300), tool("a3", 300), tool("a4")],
        "b": [tool("b1", 300), tool("b2")],
    }
    Servers(monkeypatch, servers)
    tools = registry(tmp_path, {"a": {"read_only": ["a2", "a3"]}, "b": {}}, mcp_schema_budget=1100)
    mcp = tools.extensions.mcp
    report = await connect(tools, "a")
    # a3 does not fit; the small a4 after it still does (first fit in discovery order).
    assert originals(tools) == ["a1", "a2", "a4"]
    assert [row["original_name"] for row in report["tools"]] == ["a1", "a2", "a4"]
    assert report["omitted_tools"] == [{"server": "a", "original_name": "a3"}]
    assert "enabled_tools" in report["notice"] and "1100" in report["notice"]
    used = sum(spec_size(spec) for spec in mcp.specs("build"))
    assert used == 944 and mcp.schema_usage() == {
        "limit": 1100,
        "used": used,
        "omitted_tools": {"a": 1},
    }
    # The model and the user are told on every request and in every listing.
    prompt = tools.extensions.prompt()
    assert "1 from a" in prompt and "enabled_tools" in prompt and "not callable" in prompt
    listing = tools.extensions.listing()
    assert listing["mcp_servers"][0]["tools"] == 3
    assert listing["mcp_servers"][0]["omitted_tools"] == 1
    assert listing["mcp_schema_budget"]["omitted_tools"] == {"a": 1}
    # An omitted tool has no spec in the request, so it cannot be called either.
    omitted = next(key for key, value in mcp.tools.items() if value[1] == "a3")
    assert omitted not in {spec.name for spec in tools.specs}
    with pytest.raises(ToolError, match="Unknown tool"):
        prepare(tools, omitted)
    # Plan mode filters the same exposed set; it never revives a tool build mode omitted.
    assert originals(tools, "plan") == ["a2"]

    # A later server cannot push out tools the model already has.
    report = await connect(tools, "b")
    assert originals(tools) == ["a1", "a2", "a4", "b2"]
    assert [row["original_name"] for row in report["tools"]] == ["b2"]
    assert {"server": "b", "original_name": "b1"} in report["omitted_tools"]
    assert mcp.schema_usage()["omitted_tools"] == {"a": 1, "b": 1}
    assert "1 from a, 1 from b" in tools.extensions.prompt()

    # Reconnecting the first server keeps its place instead of moving behind the second.
    await connect(tools, "a")
    assert originals(tools) == ["a1", "a2", "a4", "b2"]

    # Disconnecting frees the budget for the remaining server.
    await tools.execute(prepare(tools, "mcp_disconnect", server="a"))
    assert originals(tools) == ["b1", "b2"]
    assert "not callable" not in tools.extensions.prompt()
    await tools.close()


async def test_default_budget_bounds_a_large_server(tmp_path, monkeypatch):
    # 200 tools with maximal descriptions would be ~320,000 characters in every request.
    Servers(monkeypatch, {"big": [tool(f"t{i}", 1500) for i in range(200)]})
    tools = registry(tmp_path, {"big": {}})
    report = await connect(tools, "big")
    specs = tools.extensions.mcp.specs("build")
    assert 0 < sum(spec_size(spec) for spec in specs) <= 24_000
    assert len(report["tools"]) == len(specs) < 200
    assert len(report["omitted_tools"]) == 200 - len(specs)
    assert f"{200 - len(specs)} from big" in tools.extensions.prompt()
    await tools.close()
