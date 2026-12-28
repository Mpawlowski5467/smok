import asyncio
import json
import sys

import pytest

from smok.connections import ExternalConnections, NativeConnectionError, native
from smok.connections.service import MAX_EVENTS, MAX_OUTPUT, Run, bounded
from smok.connections.transport import native_environment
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
if mode == 'ignored_policy':
    config.setdefault('features', {})['hooks'] = True
if mode == 'unsafe_mcp':
    config['mcp_servers']['unsafe.name'] = {'enabled': True}
if mode == 'custom_catalog':
    config['model_catalog_json'] = '/private/custom-model-catalog.json'
def emit(data):
    print(json.dumps(data), flush=True)
def complete():
    emit({'method': 'turn/completed', 'params': {
        'threadId': 'thread-1', 'turn': {'id': 'turn-1', 'status': 'completed'}}})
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
if provider == 'claude-code':
    with open('invocations.jsonl', 'a') as f:
        f.write(json.dumps({'args': args, 'api_key': os.getenv('ANTHROPIC_API_KEY')}) + '\n')
    prompt = sys.stdin.read()
    if mode == 'hang':
        time.sleep(60)
    emit({'type': 'stream_event', 'event': {'delta': {'type': 'text_delta', 'text': 'Hello'}}})
    emit({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'Read', 'input': {'file_path': 'README.md'}}]}})
    if mode != 'missing_result':
        emit({'type': 'result', 'is_error': mode == 'error', 'result': 'Hello',
              'total_cost_usd': 42, 'usage': {'input_tokens': 7}})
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
    if mode in ('hang', 'hang_gated'):
        child = ("import time,pathlib;time.sleep(3);"
                 "pathlib.Path('orphan.txt').write_text('orphan')")
        if mode == 'hang_gated':
            child = ("import time,pathlib\n"
                     "pathlib.Path('child-ready').write_text('ready')\n"
                     "while not pathlib.Path('release-child').exists(): time.sleep(.01)\n"
                     "pathlib.Path('orphan.txt').write_text('orphan')\n")
        subprocess.Popen([sys.executable, '-c', child])
        time.sleep(60)
    emit({'type': 'thread.started', 'thread_id': 'thread-1'})
    emit({'type': 'turn.started'})
    emit({'type': 'item.started', 'item': {
        'id': 'command-1', 'type': 'command_execution', 'command': 'cat nonce.txt',
        'status': 'in_progress'}})
    emit({'type': 'item.completed', 'item': {
        'id': 'command-1', 'type': 'command_execution', 'command': 'cat nonce.txt',
        'status': 'completed', 'exit_code': 0, 'aggregated_output': 'nonce'}})
    emit({'type': 'item.completed', 'item': {
        'id': 'message-1', 'type': 'agent_message', 'text': 'Hello'}})
    if mode == 'error':
        emit({'type': 'turn.failed', 'error': {'message': 'SECRET'}})
    elif mode == 'error_event':
        emit({'type': 'error', 'message': 'SECRET'})
        emit({'type': 'turn.completed', 'usage': {'input_tokens': 7}})
    elif mode != 'missing_result':
        emit({'type': 'turn.completed', 'usage': {'input_tokens': 7}})
    sys.exit(1 if mode == 'nonzero' else 0)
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
    elif method == 'thread/start':
        emit({'id': identifier, 'result': {'thread': {'id': 'thread-1'}}})
    elif method == 'turn/start':
        emit({'id': identifier, 'result': {'turn': {'id': 'turn-1'}}})
        emit({'method': 'turn/started', 'params': {
            'threadId': 'thread-1', 'turn': {'id': 'turn-1'}}})
        if mode == 'malformed':
            print('not json', flush=True)
            continue
        if mode == 'large':
            print('x' * 1100000, flush=True)
            continue
        emit({'method': 'item/agentMessage/delta', 'params': {
            'threadId': 'thread-1', 'delta': 'Hello'}})
        if mode in ('approval', 'outside', 'unknown'):
            emit({'id': 'server-approval-1',
                  'method': ('unknown/request' if mode == 'unknown'
                             else 'item/commandExecution/requestApproval'),
                  'params': {'threadId': 'thread-1', 'turnId': 'turn-1', 'itemId': 'item-1',
                             'command': 'python -m unittest',
                             'cwd': '/' if mode == 'outside' else os.getcwd(),
                             'reason': 'Run project checks'}})
        elif mode == 'hang':
            subprocess.Popen([sys.executable, '-c',
                "import time,pathlib;time.sleep(3);"
                "pathlib.Path('orphan.txt').write_text('orphan')"])
        else:
            complete()
    elif method == 'turn/interrupt':
        emit({'id': identifier, 'result': {}})
    elif identifier == 'server-approval-1':
        complete()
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


async def wait_until(manager, identifier, states):
    async with asyncio.timeout(8):
        while manager.snapshot(identifier)["status"] not in states:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    return manager.snapshot(identifier)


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


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_native_completion_streams_and_preserves_unknown_subscription_cost(manager, provider):
    service = manager()
    try:
        run = await service.start(provider, "Explain the project", model="native-model")
        assert service.busy
        result = await wait_until(service, run["id"], {"completed", "failed"})
        assert result["status"] == "completed", result
        assert result["output"] == "Hello"
        assert result["cost_usd"] is None and result["cost_status"] == "unknown"
        events = service.events(run["id"])
        assert events["cursor"] > 0 and events["events"][0]["id"] == 1
        assert service.events(run["id"], events["cursor"])["events"] == []
    finally:
        await service.close()


async def test_codex_permissions_and_mcp_are_explicit_and_approvals_are_one_shot(manager, tmp_path):
    service = manager("approval")
    try:
        run = await service.start(
            "codex", "Run checks", model="native-model", permission="workspace-write"
        )
        result = await wait_until(service, run["id"], {"awaiting_approval", "failed"})
        assert result["status"] == "awaiting_approval", result
        approval = result["approvals"][0]
        assert approval["command"] == "python -m unittest"
        await service.approve(run["id"], approval["id"], "accept")
        with pytest.raises(ValueError, match="no longer pending"):
            await service.approve(run["id"], approval["id"], "accept")
        assert (await wait_until(service, run["id"], {"completed", "failed"}))[
            "status"
        ] == "completed"
        requests = invocations(tmp_path)
        thread = next(row["params"] for row in requests if row.get("method") == "thread/start")
        turn = next(row["params"] for row in requests if row.get("method") == "turn/start")
        assert thread["sandbox"] == "workspace-write"
        assert thread["approvalPolicy"] == "untrusted"
        assert thread["approvalsReviewer"] == turn["approvalsReviewer"] == "user"
        assert thread["config"]["approvals_reviewer"] == "user"
        assert thread["config"]["mcp_servers.danger_server.enabled"] is False
        assert thread["config"]["features.hooks"] is False
        assert thread["config"]["features.multi_agent"] is False
        assert turn["sandboxPolicy"]["networkAccess"] is False
        assert turn["sandboxPolicy"]["type"] == "workspaceWrite"
        assert turn["sandboxPolicy"]["excludeTmpdirEnvVar"] is True
        assert turn["sandboxPolicy"]["excludeSlashTmp"] is True
        assert turn["sandboxPolicy"]["writableRoots"] == [str(tmp_path)]
        assert turn["approvalPolicy"] == "untrusted"
    finally:
        await service.close()


async def test_codex_read_only_ignores_native_rules_and_config_inside_sandbox(manager, tmp_path):
    service = manager()
    try:
        run = await service.start(
            "codex", "Read nonce.txt", model="native-model", permission="read-only"
        )
        await service.runs[run["id"]].task
        result = service.snapshot(run["id"])
        assert result["status"] == "completed"
        assert result["approvals"] == []
        requests = invocations(tmp_path)
        assert not any(row.get("method") in {"thread/start", "turn/start"} for row in requests)
        execution = next(row for row in requests if "exec" in row.get("args", []))
        args = execution["args"]
        assert all(
            flag in args
            for flag in ("--ignore-rules", "--ignore-user-config", "--json", "--ephemeral")
        )
        assert args[args.index("--sandbox") + 1] == "read-only"
        assert args[args.index("--model") + 1] == "native-model"
        assert not any("bypass" in arg or arg == "--add-dir" for arg in args)
        config = dict(
            args[index + 1].split("=", 1) for index, arg in enumerate(args) if arg == "-c"
        )
        assert json.loads(config["approval_policy"]) == "never"
        assert json.loads(config["approvals_reviewer"]) == "user"
        assert json.loads(config["model_provider"]) == "openai"
        assert json.loads(config["mcp_servers.danger_server.enabled"]) is False
        assert json.loads(config["mcp_servers.danger_server.command"]) == "/usr/bin/false"
        assert json.loads(config["features.hooks"]) is False
        assert execution["api_key"] is None
        items = [
            event["data"]["item"]
            for event in service.events(run["id"])["events"]
            if event["type"] == "item"
        ]
        assert any(item.get("type") == "command_execution" for item in items)
        assert result["output"] == "Hello"
    finally:
        await service.close()


async def test_codex_read_only_disables_mcp_reintroduced_by_project_config(manager, tmp_path):
    service = manager("project_mcp")
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        await service.runs[run["id"]].task
        assert service.snapshot(run["id"])["status"] == "completed"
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
    finally:
        await service.close()


async def test_codex_read_only_refuses_ambiguous_mcp_transport(manager, tmp_path):
    service = manager("mixed_mcp")
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        await service.runs[run["id"]].task
        assert service.snapshot(run["id"])["status"] == "failed"
        assert not any("exec" in row.get("args", []) for row in invocations(tmp_path))
    finally:
        await service.close()


@pytest.mark.parametrize(
    "mode,permission",
    [("approval", "read-only"), ("outside", "workspace-write"), ("unknown", "workspace-write")],
)
async def test_codex_unavailable_permissions_are_declined(manager, tmp_path, mode, permission):
    service = manager(mode)
    try:
        if permission == "read-only":
            # Defensive handling remains strict even though exec never requests approvals.
            replies = []

            class FakeLines:
                async def send(self, message):
                    replies.append(message)

            class FakeRpc:
                lines = FakeLines()

            run = Run("codex", "native-model", "read-only", thread="thread", turn="turn")
            await service._approval(
                run,
                FakeRpc(),
                {
                    "id": "unexpected",
                    "method": "item/commandExecution/requestApproval",
                    "params": {"threadId": "thread", "turnId": "turn", "command": "cat x"},
                },
            )
            assert replies == [{"id": "unexpected", "result": {"decision": "decline"}}]
            assert not run.pending
            return
        run = await service.start("codex", "Test", model="native-model", permission=permission)
        result = await wait_until(service, run["id"], {"completed", "failed"})
        assert result["status"] == "completed"
        assert not result["approvals"]
        reply = next(row for row in invocations(tmp_path) if row.get("id") == "server-approval-1")
        assert "error" in reply or reply["result"]["decision"] == "decline"
    finally:
        await service.close()


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_api_billing_requires_explicit_opt_in(manager, tmp_path, provider):
    service = manager("api")
    try:
        run = await service.start(provider, "Test", model="native-model")
        result = await wait_until(service, run["id"], {"failed", "completed"})
        assert result["status"] == "failed" and "billing" in result["error"]
        if (tmp_path / "invocations.jsonl").exists():
            assert not any(
                row.get("method") == "turn/start"
                or "--print" in row.get("args", [])
                or "exec" in row.get("args", [])
                for row in invocations(tmp_path)
            )
        await service.runs[run["id"]].task
        run = await service.start(provider, "Test", model="native-model", allow_api_billing=True)
        assert (await wait_until(service, run["id"], {"completed", "failed"}))[
            "status"
        ] == "completed"
    finally:
        await service.close()


def test_claude_flags_keep_subscription_auth_and_confine_file_tools():
    read = native.claude_command(["claude"], "read-only", None)
    write = native.claude_command(["claude"], "workspace-write", "sonnet")
    for args in (read, write):
        assert "--bare" not in args and "--dangerously-skip-permissions" not in args
        assert "--restricted" in args and "--safe-mode" in args and "--strict-mcp-config" in args
        assert args[args.index("--setting-sources") + 1] == ""
        assert args[args.index("--permission-prompts") + 1] == "none"
        assert "Bash" not in args[args.index("--tools") + 1]
        assert "Agent" not in args[args.index("--tools") + 1]
    assert "Write" not in read[read.index("--tools") + 1]
    assert "Write" in write[write.index("--tools") + 1]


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
    assert native_environment(True)["ANTHROPIC_API_KEY"] == "private"
    assert "ANTHROPIC_BASE_URL" not in native_environment(True)


@pytest.mark.parametrize("mode", ["malformed", "large"])
async def test_codex_malformed_or_oversized_output_fails_and_cleans_up(manager, mode):
    service = manager(mode)
    run = await service.start("codex", "Test", model="native-model")
    await service.runs[run["id"]].task
    assert service.snapshot(run["id"])["status"] == "failed"
    assert not service.busy and service.runs[run["id"]].rpc is None
    await service.close()


@pytest.mark.parametrize("mode", ["missing_result", "error"])
async def test_claude_requires_success_result_even_with_zero_exit(manager, mode):
    service = manager(mode)
    run = await service.start("claude-code", "Test")
    await service.runs[run["id"]].task
    assert service.snapshot(run["id"])["status"] == "failed"
    await service.close()


@pytest.mark.parametrize("mode", ["missing_result", "error", "error_event", "nonzero"])
async def test_codex_exec_requires_successful_json_completion_and_zero_exit(manager, mode):
    service = manager(mode)
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        await service.runs[run["id"]].task
        result = service.snapshot(run["id"])
        assert result["status"] == "failed"
        assert result["output"] == "Hello"
        assert "SECRET" not in json.dumps(result)
        assert not service.busy
    finally:
        await service.close()


async def test_codex_exec_missing_safety_flags_fails_without_inference(manager, tmp_path):
    service = manager("unsupported_exec")
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        await service.runs[run["id"]].task
        result = service.snapshot(run["id"])
        assert result["status"] == "failed"
        assert "--ignore-rules" in result["error"]
        assert not any(
            "exec" in row.get("args", []) or row.get("method") == "turn/start"
            for row in invocations(tmp_path)
        )
    finally:
        await service.close()


async def test_codex_exec_cancel_kills_the_command_process_group(manager, tmp_path):
    service = manager("hang_gated")
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        async with asyncio.timeout(8):
            while not (tmp_path / "child-ready").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        assert not (tmp_path / "orphan.txt").exists()
        assert (await service.cancel(run["id"]))["status"] == "cancelled"
        assert not service.busy
        # A surviving descendant may write only after cancellation has completed.
        # Scheduler delays before cancel can no longer create a false orphan result.
        (tmp_path / "release-child").write_text("release")
        await asyncio.sleep(1)
        assert not (tmp_path / "orphan.txt").exists()
    finally:
        await service.close()


async def test_codex_gated_child_fixture_writes_when_not_cancelled(manager, tmp_path):
    service = manager("hang_gated")
    try:
        run = await service.start("codex", "Read nonce.txt", model="native-model")
        async with asyncio.timeout(8):
            while not (tmp_path / "child-ready").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        assert not (tmp_path / "orphan.txt").exists()
        (tmp_path / "release-child").write_text("release")
        async with asyncio.timeout(5):
            while not (tmp_path / "orphan.txt").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        assert (tmp_path / "orphan.txt").read_text() == "orphan"
        assert service.busy
        await service.cancel(run["id"])
    finally:
        await service.close()


async def test_busy_cancel_timeout_and_descendant_cleanup(manager, tmp_path):
    service = manager("hang")
    run = await service.start("codex", "Test", model="native-model", seconds=1)
    with pytest.raises(RuntimeError, match="active"):
        await service.start("claude-code", "Concurrent edit")
    await service.runs[run["id"]].task
    assert service.snapshot(run["id"])["status"] == "timed_out"
    assert not service.busy
    run = await service.start("claude-code", "Test")
    await service.cancel(run["id"])  # Also covers cancellation before the task starts.
    assert service.snapshot(run["id"])["status"] == "cancelled"
    await service.close()
    await asyncio.sleep(3.1)
    assert not (tmp_path / "orphan.txt").exists()


def test_event_and_output_bounds_have_explicit_truncation():
    run = Run("codex", None, "read-only")
    run.text("x" * (MAX_OUTPUT + 1))
    for _ in range(MAX_EVENTS + 1):
        run.event("item", {"token": "SECRET", "text": "event"})
    assert len(run.output) == MAX_OUTPUT
    assert len(run.history) == MAX_EVENTS and run.truncated
    assert "SECRET" not in json.dumps(list(run.history))


async def test_invalid_inputs_do_not_spawn_or_start(manager, tmp_path):
    service = manager()
    for kwargs in (
        {"permission": "bypass"},
        {"model": "--evil"},
        {"seconds": float("nan")},
        {"allow_api_billing": "yes"},
    ):
        with pytest.raises(ValueError):
            await service.start("codex", "Test", **{"model": "native-model", **kwargs})
    assert not service.runs and not (tmp_path / "invocations.jsonl").exists()
    await service.close()


@pytest.mark.parametrize("mode", ["unsafe_mcp", "ignored_policy"])
async def test_codex_refuses_unenforceable_inherited_configuration(manager, tmp_path, mode):
    service = manager(mode)
    try:
        run = await service.start("codex", "Test", model="native-model")
        await service.runs[run["id"]].task
        assert service.snapshot(run["id"])["status"] == "failed"
        assert not any(
            row.get("method") in {"thread/start", "turn/start"} for row in invocations(tmp_path)
        )
    finally:
        await service.close()


@pytest.mark.parametrize("mode", ["unsafe_url", "token_url"])
async def test_login_refuses_non_official_or_credential_bearing_urls(manager, mode):
    service = manager(mode)
    try:
        with pytest.raises(NativeConnectionError, match="unsupported login URL"):
            await service.login("codex")
        assert service.login_rpc is None
    finally:
        await service.close()


async def test_codex_needs_explicit_catalog_model_without_inherited_default(manager, tmp_path):
    service = manager()
    try:
        with pytest.raises(ValueError, match="Choose a Codex model"):
            await service.start("codex", "Test")
        assert not (tmp_path / "invocations.jsonl").exists()
        run = await service.start("codex", "Test", model="unknown-model")
        await service.runs[run["id"]].task
        assert service.snapshot(run["id"])["status"] == "failed"
        assert not any(
            row.get("method") in {"thread/start", "turn/start"} for row in invocations(tmp_path)
        )
    finally:
        await service.close()


@pytest.mark.parametrize("permission", ["read-only", "workspace-write"])
async def test_custom_codex_catalog_uses_official_bundled_choices(manager, permission):
    service = manager("custom_catalog")
    try:
        catalog = await service.models("codex")
        assert catalog["source"] == "bundled-native"
        assert "custom Codex catalog is preserved" in catalog["note"]
        assert "Account availability has not been tested" in catalog["note"]
        assert [row["id"] for row in catalog["models"]] == ["native-model"]
        assert all(row["default"] is False for row in catalog["models"])
        assert "/private/" not in json.dumps(catalog)
        run = await service.start("codex", "Test", model="native-model", permission=permission)
        await service.runs[run["id"]].task
        assert service.snapshot(run["id"])["status"] == "completed"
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
        run = await service.start("claude-code", "Test")
        await service.runs[run["id"]].task
        result = service.snapshot(run["id"])
        assert result["status"] == "failed" and "sensitive" not in json.dumps(result)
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


def test_a_command_that_is_cut_for_the_approval_says_so():
    command = "echo " + "a" * 9000 + "; rm -rf build"
    shown = bounded(command)
    assert len(shown) <= 8000 and shown.endswith("more characters are not shown]")
    assert bounded(shown) == shown and bounded("a" * 8000) == "a" * 8000
