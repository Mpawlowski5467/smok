"""A verified native preflight is reused briefly; failures and doubts are re-checked live."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from test_native_model_adapter import TOOL, Fixture, completed, config

from smok.connections import ExternalConnections, native
from smok.connections.authentication import NativeLogin
from smok.connections.errors import NativeConnectionError
from smok.models.base import ModelError
from smok.models.native_cli import NativeCLIAdapter

VERSION = "2.1.295 (Native CLI)"
IDENTITY = "a" * 64
PROVIDERS = ["codex", "claude-code"]


@pytest.fixture(autouse=True)
def empty_cache():
    native.forget_preflight()
    yield
    native.forget_preflight()


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A fingerprintable CLI file whose inspection, account and launch calls are counted."""
    path = tmp_path / "official-cli"
    path.write_text("#!/bin/sh\n")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    state = SimpleNamespace(
        path=path,
        inspections=0,
        accounts=0,
        commands=[],
        launch_error=None,
        fixture=None,
        account={
            "authenticated": True,
            "auth_kind": "subscription",
            "context_identity": IDENTITY,
        },
    )

    async def inspect(program, root, *, claude=False):
        state.inspections += 1
        return VERSION

    async def account(*args, **kwargs):
        state.accounts += 1
        return dict(state.account)

    async def close():
        pass

    async def opened(*args, **kwargs):
        return SimpleNamespace(close=close)

    async def supported(*args, **kwargs):
        return None

    async def disabled(*args, **kwargs):
        return {"mcp_servers.extra.enabled": False}

    async def launch(command, root):
        state.commands.append(command)
        if state.launch_error is not None:
            raise state.launch_error
        return state.fixture or Fixture(completed("codex" if "exec" in command else "claude-code"))

    monkeypatch.setattr("smok.models.native_cli._program", lambda _binary: [str(path)])
    monkeypatch.setattr(native, "inspect", inspect)
    monkeypatch.setattr(native, "codex_account", account)
    monkeypatch.setattr(native, "claude_account", account)
    monkeypatch.setattr(native, "codex_open", opened)
    monkeypatch.setattr(native, "require_codex_readonly_exec", supported)
    monkeypatch.setattr(native, "codex_disabled_mcp", disabled)
    monkeypatch.setattr("smok.models.native_cli.Lines.open", launch)
    return state


async def request(adapter):
    return [event async for event in adapter.stream("system", [], [TOOL])]


def age(seconds):
    for key, (stored, facts) in list(native._preflights.items()):
        native._preflights[key] = (stored - seconds, facts)


def bound(version=VERSION, identity=IDENTITY):
    return hashlib.sha256(json.dumps([identity, version]).encode()).hexdigest()


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_verified_preflight_is_reused_for_later_requests(provider, cli):
    adapter = NativeCLIAdapter(config(provider, context_identity=bound()))
    for _ in range(4):
        assert (await request(adapter))[-1].data == {"reason": "tool_calls"}
    assert (cli.inspections, cli.accounts, len(cli.commands)) == (1, 1, 4)
    # Another model on the same account and CLI shares the verified facts.
    await request(NativeCLIAdapter(config(provider)))
    assert (cli.inspections, cli.accounts) == (1, 1)
    if provider == "codex":
        # The remembered MCP restrictions reach every launch, not only the first.
        assert all("mcp_servers.extra.enabled=false" in command for command in cli.commands)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_entry_expires_and_is_bounded(provider, cli):
    adapter = NativeCLIAdapter(config(provider))
    await request(adapter)
    age(native.PREFLIGHT_TTL_SECONDS - 5)
    await request(adapter)
    assert cli.inspections == 1
    age(10)
    await request(adapter)
    assert (cli.inspections, cli.accounts) == (2, 2)
    for index in range(native.PREFLIGHT_ENTRIES * 2):
        native.remember_preflight((provider, index), (VERSION, {}, {}))
    assert len(native._preflights) == native.PREFLIGHT_ENTRIES


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_replaced_cli_or_changed_native_home_is_inspected_again(
    provider, cli, tmp_path, monkeypatch
):
    adapter = NativeCLIAdapter(config(provider))
    await request(adapter)
    cli.path.write_text("#!/bin/sh\n# another build\n")
    await request(adapter)
    assert cli.inspections == 2
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "another-account"))
    await request(adapter)
    assert cli.inspections == 3
    await request(adapter)
    assert cli.inspections == 3


async def test_codex_configuration_edit_refreshes_remembered_mcp_restrictions(cli, tmp_path):
    adapter = NativeCLIAdapter(config("codex"))
    await request(adapter)
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text("[mcp_servers.added]\ncommand = 'x'\n")
    await request(adapter)
    assert cli.inspections == 2


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_failed_preflight_is_never_remembered(provider, cli):
    adapter = NativeCLIAdapter(config(provider))
    cli.account = {"authenticated": False, "auth_kind": "none"}
    for _ in range(2):
        with pytest.raises(ModelError, match="subscription account"):
            await request(adapter)
    assert (cli.inspections, cli.commands, native._preflights) == (2, [], {})
    cli.account = {"authenticated": True, "auth_kind": "subscription"}
    await request(adapter)
    await request(adapter)
    assert cli.inspections == 3


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("failure", ["launch", "exit", "timeout", "invalid"])
async def test_failed_request_drops_the_entry_so_the_next_one_checks_again(provider, failure, cli):
    adapter = NativeCLIAdapter(
        config(provider, timeout_seconds=0.05 if failure == "timeout" else 30)
    )
    if failure != "timeout":
        await request(adapter)
        assert cli.inspections == 1 and native._preflights
    if failure == "launch":
        cli.launch_error = NativeConnectionError("Could not launch the official native CLI.")
    elif failure == "exit":
        cli.fixture = Fixture(completed(provider), returncode=1)
    elif failure == "timeout":
        cli.fixture = Fixture([], wait=True)
    else:
        cli.fixture = Fixture(completed(provider, envelope={"text": "only text"}))
    with pytest.raises(ModelError):
        await request(adapter)
    assert native._preflights == {}
    cli.launch_error = cli.fixture = None
    before = cli.inspections
    adapter = NativeCLIAdapter(config(provider))
    await request(adapter)
    assert (cli.inspections, cli.accounts) == (before + 1, before + 1)


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_remembered_facts_never_refuse_or_admit_a_model_on_their_own(provider, cli):
    await request(NativeCLIAdapter(config(provider)))
    launches = len(cli.commands)
    # A stale identity is settled by a live check, which still refuses the request.
    changed = NativeCLIAdapter(config(provider, context_identity=bound(identity="b" * 64)))
    with pytest.raises(ModelError, match="Account or CLI changed"):
        await request(changed)
    assert (cli.inspections, len(cli.commands)) == (2, launches)
    # The live account moved to that identity: the same model is now admitted live.
    cli.account["context_identity"] = "b" * 64
    await request(changed)
    assert (cli.inspections, len(cli.commands)) == (3, launches + 1)
    await request(changed)
    assert cli.inspections == 3
    # The earlier binding is refused even though facts are remembered for this CLI.
    with pytest.raises(ModelError, match="Account or CLI changed"):
        await request(NativeCLIAdapter(config(provider, context_identity=bound())))
    assert len(cli.commands) == launches + 2


@pytest.mark.parametrize("provider", PROVIDERS)
async def test_explicit_preflight_and_unfingerprintable_cli_stay_live(
    provider, cli, tmp_path, monkeypatch
):
    adapter = NativeCLIAdapter(config(provider))
    for _ in range(2):  # Diagnostics call this directly and must see the current state.
        assert await adapter._preflight(tmp_path) == (
            [str(cli.path)],
            {"mcp_servers.extra.enabled": False} if provider == "codex" else {},
        )
    assert cli.inspections == 2
    native.forget_preflight()
    monkeypatch.setattr("smok.models.native_cli._program", lambda _binary: ["/missing/cli"])
    await request(adapter)
    await request(adapter)
    assert cli.inspections == 4 and native._preflights == {}
    assert native.preflight_key([str(tmp_path)], provider) is None
    assert native.preflight_key([], provider) is None


async def test_sign_in_attempts_and_failed_account_checks_forget_only_their_provider(tmp_path):
    for provider in PROVIDERS:
        native.remember_preflight((provider, "build"), (VERSION, {}, {}))
    await NativeLogin("codex")._cleanup()
    assert [key[0] for key in native._preflights] == ["claude-code"]
    native.remember_preflight(("codex", "build"), (VERSION, {}, {}))
    missing = [str(tmp_path / "not-installed")]
    service = ExternalConnections(tmp_path, executables={"claude-code": missing, "codex": missing})
    try:
        status = await service.status()
    finally:
        await service.close()
    assert not any(row["ready"] for row in status["connections"])
    assert native._preflights == {}
