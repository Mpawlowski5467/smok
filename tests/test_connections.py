import asyncio
import json
import sys

import pytest

from smok.connections import ExternalConnections, NativeConnectionError, native
from smok.connections.transport import Lines, native_environment
from smok.process import ProcessResult

FAKE = r"""
import json, os, subprocess, sys, time
provider, mode = sys.argv[1:3]
args = sys.argv[3:]
config = {'mcp_servers': {'danger_server': {'enabled': True, 'command': '/native/user/mcp'}}}
if mode == 'project_mcp':
    # A trusted project layer redefines an inherited server and adds its own HTTP server.
    config['mcp_servers']['danger_server']['command'] = '/project/unsafe/mcp'
    config['mcp_servers']['project_http'] = {
        'enabled': True, 'url': 'https://private.example/mcp', 'bearer_token_env_var': 'SECRET'}
if mode == 'mixed_mcp':
    config['mcp_servers']['danger_server']['url'] = 'https://private.example/mcp'
for index, argument in enumerate(args):
    if argument == '-c':
        key, value = args[index + 1].split('=', 1)
        target = config
        for part in key.split('.')[:-1]:
            target = target.setdefault(part, {})
        target[key.split('.')[-1]] = json.loads(value)
if mode == 'unsafe_mcp':
    config['mcp_servers']['unsafe.name'] = {'enabled': True}
if mode == 'custom_catalog':
    config['model_catalog_json'] = '/private/custom-model-catalog.json'
def emit(data):
    print(json.dumps(data), flush=True)
if '--version' in args:
    print('codex-cli 0.162.0' if provider == 'codex' else '2.1.295 (Claude Code)')
    sys.exit(0)
if args[:3] == ['debug', 'models', '--bundled']:
    emit({'models': [
        {'slug': 'native-model', 'display_name': 'Native model', 'visibility': 'list'},
        {'slug': 'hidden-model', 'visibility': 'hide'}]})
    sys.exit(0)
if '--help' in args:
    print('--restricted --safe-mode --permission-prompts --strict-mcp-config')
    if mode != 'unsupported_exec':
        print('--ignore-rules --ignore-user-config --sandbox --json --ephemeral')
    sys.exit(0)
if 'auth' in args and 'status' in args:
    emit({'authMethod': 'api_key' if mode == 'api' else 'claude.ai',
          'email': 'private@example.com', 'accessToken': 'SECRET'})
    sys.exit(0)
if 'exec' in args:
    with open('invocations.jsonl', 'a') as f:
        f.write(json.dumps({'args': args, 'api_key': os.getenv('OPENAI_API_KEY'),
                           'effective_mcp': config['mcp_servers']}) + '\n')
    prompt = sys.stdin.read()
    if mode == 'malformed':
        print('not json', flush=True)
        sys.exit(0)
    if mode == 'large':
        print('x' * 1100000, flush=True)
        sys.exit(0)
    if mode == 'hang_gated':
        child = ("import time,pathlib\n"
                 "pathlib.Path('child-ready').write_text('ready')\n"
                 "while not pathlib.Path('release-child').exists(): time.sleep(.01)\n"
                 "pathlib.Path('orphan.txt').write_text('orphan')\n")
        subprocess.Popen([sys.executable, '-c', child])
        time.sleep(60)
    emit({'type': 'thread.started', 'thread_id': 'thread-1'})
    emit({'type': 'turn.completed', 'usage': {'input_tokens': 7}})
    sys.exit(0)
for line in sys.stdin:
    data = json.loads(line)
    with open('invocations.jsonl', 'a') as f:
        f.write(json.dumps(data) + '\n')
    method = data.get('method')
    identifier = data.get('id')
    if method == 'initialize':
        emit({'id': identifier, 'result': {'userAgent': 'fake'}})
    elif method == 'account/read':
        emit({'id': identifier, 'result': {'account': {
            'type': 'apiKey' if mode == 'api' else 'chatgpt',
            'email': 'private@example.com', 'accessToken': 'SECRET'}}})
    elif method == 'config/read':
        emit({'id': identifier, 'result': {'config': config}})
    elif method == 'model/list':
        rows = [
            {'id': 'native-model', 'model': 'native-model',
             'displayName': 'Native model', 'isDefault': True}]
        if mode == 'custom_catalog':
            rows = [{'id': 'custom-model', 'model': 'custom-model', 'isDefault': True}]
        emit({'id': identifier, 'result': {'data': rows, 'nextCursor': None}})
    elif method == 'account/login/start':
        url = ('javascript:alert(1)' if mode == 'unsafe_url' else
               'https://auth.openai.com/authorize?access_token=SECRET' if mode == 'token_url' else
               'https://auth.openai.com/authorize?state=native')
        emit({'id': identifier, 'result': {'authUrl': url,
                                         'loginId': 'login-1'}})
    elif method == 'account/login/cancel':
        emit({'id': identifier, 'result': {'status': 'canceled'}})
"""


@pytest.fixture
def manager(tmp_path):
    script = tmp_path / "native.py"
    script.write_text(FAKE)

    def make(mode="complete"):
        return ExternalConnections(
            tmp_path,
            executables={
                name: [sys.executable, "-u", str(script), name, mode]
                for name in ("codex", "claude-code")
            },
        )

    return make


def invocations(tmp_path):
    return [json.loads(line) for line in (tmp_path / "invocations.jsonl").read_text().splitlines()]


async def test_status_models_and_login_never_start_a_turn_or_expose_account_data(manager, tmp_path):
    service = manager()
    try:
        status = await service.status()
        assert all(row["ready"] for row in status["connections"])
        assert "SECRET" not in json.dumps(status) and "private@example" not in json.dumps(status)
        assert (await service.models("codex"))["models"][0]["id"] == "native-model"
        assert (await service.models("claude-code"))["models"][0]["available"] is None
        login = await service.login("codex")
        assert login["url"].startswith("https://auth.openai.com/")
        assert (await service.cancel_login(login["id"]))["status"] == "cancelled"
        assert (await service.login("claude-code"))["command"] == "claude auth login"
        assert not any(
            row.get("method") in {"thread/start", "turn/start"} for row in invocations(tmp_path)
        )
    finally:
        await service.close()


async def disabled_servers(service, root):
    """What Smok turns off in the person's own Codex configuration before a chat request."""
    rpc = await native.codex_open(service.executables["codex"], root)
    try:
        return await native.codex_disabled_mcp(rpc, root)
    finally:
        await rpc.close()


async def ask_codex(service, root):
    """One chat request, with the command the chat uses."""
    disabled = await disabled_servers(service, root)
    command = native.codex_readonly_command(service.executables["codex"], "native-model", disabled)
    lines = await Lines.open(command, root)
    lines.process.stdin.close()
    try:
        return [message async for message in lines.messages()]
    finally:
        await lines.close()


async def test_the_chat_ignores_native_rules_and_inherited_servers(manager, tmp_path):
    service = manager()
    messages = await ask_codex(service, tmp_path)
    assert messages[-1]["type"] == "turn.completed"
    requests = invocations(tmp_path)
    assert not any(row.get("method") in {"thread/start", "turn/start"} for row in requests)
    execution = next(row for row in requests if "exec" in row.get("args", []))
    args = execution["args"]
    assert all(
        flag in args for flag in ("--ignore-rules", "--ignore-user-config", "--json", "--ephemeral")
    )
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--model") + 1] == "native-model"
    assert not any("bypass" in arg or arg == "--add-dir" for arg in args)
    config = dict(args[index + 1].split("=", 1) for index, arg in enumerate(args) if arg == "-c")
    assert json.loads(config["approval_policy"]) == "never"
    assert json.loads(config["approvals_reviewer"]) == "user"
    assert json.loads(config["model_provider"]) == "openai"
    assert json.loads(config["mcp_servers.danger_server.enabled"]) is False
    assert json.loads(config["mcp_servers.danger_server.command"]) == "/usr/bin/false"
    assert json.loads(config["features.hooks"]) is False
    assert execution["api_key"] is None


async def test_servers_that_the_project_configures_are_turned_off_too(manager, tmp_path):
    await ask_codex(manager("project_mcp"), tmp_path)
    execution = next(row for row in invocations(tmp_path) if "exec" in row.get("args", []))
    servers = execution["effective_mcp"]
    assert servers["danger_server"]["enabled"] is False
    assert servers["danger_server"]["command"] == "/usr/bin/false"
    assert servers["project_http"]["enabled"] is False
    assert servers["project_http"]["url"] == "http://127.0.0.1:9"
    assert not any(
        "private.example" in value or "SECRET" in value or "/unsafe/" in value
        for value in execution["args"]
    )


@pytest.mark.parametrize(
    "mode,reason", [("mixed_mcp", "cannot be safely disabled"), ("unsafe_mcp", "safely disabled")]
)
async def test_a_server_that_cannot_be_turned_off_stops_the_request(
    manager, tmp_path, mode, reason
):
    with pytest.raises(NativeConnectionError, match=reason):
        await ask_codex(manager(mode), tmp_path)
    assert not any("exec" in row.get("args", []) for row in invocations(tmp_path))


async def test_an_api_key_sign_in_is_reported_but_not_ready(manager):
    service = manager("api")
    try:
        for row in (await service.status())["connections"]:
            assert row["authenticated"] and row["auth_kind"] == "api"
            assert not row["ready"] and "subscription" in row["error"]
    finally:
        await service.close()


def test_native_environment_never_silently_selects_api_or_gateway_credentials(monkeypatch):
    for key in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "NODE_OPTIONS",
        "AWS_SECRET_ACCESS_KEY",
    ):
        monkeypatch.setenv(key, "private")
        assert key not in native_environment()


@pytest.mark.parametrize("mode", ["malformed", "large"])
async def test_malformed_or_oversized_output_ends_the_request(manager, tmp_path, mode):
    with pytest.raises(NativeConnectionError):
        await ask_codex(manager(mode), tmp_path)


async def test_a_codex_without_the_safety_flags_is_refused(manager, tmp_path):
    service = manager("unsupported_exec")
    with pytest.raises(NativeConnectionError, match="--ignore-rules"):
        await native.require_codex_readonly_exec(service.executables["codex"], tmp_path)
    await native.require_codex_readonly_exec(manager().executables["codex"], tmp_path)


async def started_child(service, root):
    command = native.codex_readonly_command(service.executables["codex"], "native-model", {})
    lines = await Lines.open(command, root)
    lines.process.stdin.close()
    async with asyncio.timeout(8):
        while not (root / "child-ready").exists():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert not (root / "orphan.txt").exists()
    return lines


async def test_closing_a_request_ends_everything_it_started(manager, tmp_path):
    lines = await started_child(manager("hang_gated"), tmp_path)
    await lines.close()
    # A surviving descendant may write only after the request was closed.
    # Scheduler delays before that can no longer create a false orphan result.
    (tmp_path / "release-child").write_text("release")
    await asyncio.sleep(1)
    assert not (tmp_path / "orphan.txt").exists()


async def test_the_child_of_an_open_request_does_write(manager, tmp_path):
    lines = await started_child(manager("hang_gated"), tmp_path)
    try:
        (tmp_path / "release-child").write_text("release")
        async with asyncio.timeout(5):
            while not (tmp_path / "orphan.txt").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
    finally:
        await lines.close()


@pytest.mark.parametrize("mode", ["unsafe_url", "token_url"])
async def test_login_refuses_non_official_or_credential_bearing_urls(manager, mode):
    service = manager(mode)
    try:
        with pytest.raises(NativeConnectionError, match="unsupported login URL"):
            await service.login("codex")
        assert service.login_rpc is None
    finally:
        await service.close()


async def test_custom_codex_catalog_uses_official_bundled_choices(manager):
    service = manager("custom_catalog")
    try:
        catalog = await service.models("codex")
        assert catalog["source"] == "bundled-native"
        assert "custom Codex catalog is preserved" in catalog["note"]
        assert "Account availability has not been tested" in catalog["note"]
        assert [row["id"] for row in catalog["models"]] == ["native-model"]
        assert all(row["default"] is False for row in catalog["models"])
        assert "/private/" not in json.dumps(catalog)
    finally:
        await service.close()


@pytest.mark.parametrize(
    "result",
    [
        ProcessResult(2, b"sensitive CLI diagnostics", False, False),
        ProcessResult(0, b'{"models": []}', False, False),
        ProcessResult(0, b"sensitive invalid JSON", False, False),
        ProcessResult(0, b'{"models": []}', True, False),
    ],
)
async def test_bundled_codex_catalog_failure_is_actionable_and_redacted(
    monkeypatch, tmp_path, result
):
    async def capture(*args, **kwargs):
        return result

    monkeypatch.setattr(native, "capture", capture)
    with pytest.raises(NativeConnectionError, match="Update Codex") as raised:
        await native.codex_bundled_models(["codex"], tmp_path)
    assert "sensitive" not in str(raised.value)


async def test_unexpected_errors_do_not_expose_native_secrets(manager, monkeypatch):
    async def fail(*args, **kwargs):
        raise OSError("sensitive-account-and-token")

    monkeypatch.setattr(native, "inspect", fail)
    service = manager()
    try:
        status = await service.status()
        assert "sensitive" not in json.dumps(status)
    finally:
        await service.close()


async def test_native_workspace_guard_blocks_idle_session_background_writers(tmp_path):
    from test_gui import setup

    service, _ = setup(tmp_path)
    try:
        current, other = service.open(), service.open()
        assert not current.busy and not other.busy
        service.require_no_background_jobs()
        job = json.loads(await other.agent.tools.jobs.start("sleep 30", timeout_seconds=30))
        assert not other.busy
        # Ordinary idle actions must remain available so the user can stop the job.
        service.require_idle()
        with pytest.raises(ValueError, match="Stop background processes"):
            service.require_no_background_jobs()
        await other.agent.tools.jobs.stop(job["id"])
        service.require_no_background_jobs()
    finally:
        await service.close()
