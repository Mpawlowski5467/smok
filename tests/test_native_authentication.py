"""Deterministic official-login lifecycle checks; never contact an account provider."""

import asyncio
import json
import sys

import pytest

from smok.connections import ExternalConnections, NativeConnectionError
from smok.connections import authentication as auth

FAKE_AUTH = r"""
import json, os, pathlib, subprocess, sys, time
provider, mode = sys.argv[1:3]
args = sys.argv[3:]
def emit(data):
    print(json.dumps(data), flush=True)
def record(data):
    with open('auth-invocations.jsonl', 'a') as f:
        f.write(json.dumps(data) + '\n')
def account():
    return None if mode == 'unconfirmed' else {'type': 'apiKey' if mode == 'api' else 'chatgpt'}
def completed(success=True, identifier='login-1'):
    emit({'method': 'account/login/completed', 'params': {
        'loginId': identifier, 'success': success, 'error': 'SECRET private@example.com'}})
if '--version' in args:
    print('codex-cli 0.162.0' if provider == 'codex' else '2.1.295 (Claude Code)')
    sys.exit(0)
if '--help' in args:
    print('--restricted --safe-mode --permission-prompts --strict-mcp-config')
    sys.exit(0)
if 'auth' in args and 'status' in args:
    emit({'authMethod': 'none' if mode == 'unconfirmed' else
          'api_key' if mode == 'api' else 'claude.ai', 'accessToken': 'SECRET'})
    sys.exit(1 if mode == 'unconfirmed' else 0)
if provider == 'claude-code':
    record({'args': args, 'key': os.getenv('ANTHROPIC_API_KEY'),
            'token': os.getenv('CLAUDE_CODE_OAUTH_TOKEN')})
    print('https://claude.ai/oauth/authorize?access_token=SECRET', flush=True)
    print('SECRET private@example.com', file=sys.stderr, flush=True)
    if mode == 'waiting':
        subprocess.Popen([sys.executable, '-c',
            "import time,pathlib;time.sleep(0.5);pathlib.Path('orphan.txt').write_text('bad')"])
        time.sleep(60)
    sys.exit(1 if mode == 'failed' else 0)
for line in sys.stdin:
    data = json.loads(line)
    record(data)
    method, identifier = data.get('method'), data.get('id')
    if method == 'initialize':
        emit({'id': identifier, 'result': {}})
    elif method == 'account/login/start':
        if mode == 'early':
            completed()
        emit({'id': identifier, 'result': {'authUrl': 'https://auth.openai.com/authorize?state=nonce',
                                         'loginId': 'login-1'}})
        completed(False, 'another-login')
        if mode == 'disconnected':
            sys.exit(1)
        if mode not in ('early', 'waiting'):
            completed(mode != 'failed')
    elif method == 'account/login/cancel':
        emit({'id': identifier, 'result': {'status': 'canceled'}})
    elif method == 'account/read':
        emit({'id': identifier, 'result': {'account': account()}})
"""


@pytest.fixture
def manager(tmp_path):
    script = tmp_path / "fake-auth.py"
    script.write_text(FAKE_AUTH)

    def make(mode="complete"):
        return ExternalConnections(
            tmp_path,
            executables={
                name: [sys.executable, "-u", str(script), name, mode]
                for name in ("codex", "claude-code")
            },
        )

    return make


def invocations(root):
    file = root / "auth-invocations.jsonl"
    return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


async def finished(service, identifier):
    await asyncio.wait_for(service.logins[identifier].task, timeout=5)
    result = service.login_status(identifier)
    assert not service.login_busy
    assert service.login_rpc is None
    assert "SECRET" not in json.dumps(result)
    assert "private@example" not in json.dumps(result)
    return result


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_official_login_completes_and_confirms_subscription(manager, tmp_path, provider):
    service = manager()
    try:
        login = await service.login(provider)
        assert login["kind"] == "browser" and login["status"] == "waiting"
        assert login["opened"] is (provider == "claude-code")
        assert login["reused"] is False
        result = await finished(service, login["id"])
        assert result["status"] == "completed"
        assert result["authenticated"] and result["auth_kind"] == "subscription"
        assert result["url"] is None
        assert result in (await service.status())["logins"]
        calls = invocations(tmp_path)
        assert not any(row.get("method") in {"turn/start", "thread/start"} for row in calls)
        assert not any("--print" in row.get("args", []) for row in calls)
        if provider == "claude-code":
            assert calls[0]["args"][-3:] == ["auth", "login", "--claudeai"]
    finally:
        await service.close()


async def test_codex_completion_can_arrive_before_login_start_reply(manager):
    service = manager("early")
    try:
        login = await service.login("codex")
        assert (await finished(service, login["id"]))["status"] == "completed"
    finally:
        await service.close()


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
@pytest.mark.parametrize("mode", ["failed", "unconfirmed", "api"])
async def test_login_does_not_claim_success_without_confirmed_subscription(manager, mode, provider):
    service = manager(mode)
    try:
        login = await service.login(provider)
        result = await finished(service, login["id"])
        assert result["status"] == "failed" and result["error"]
        assert result["url"] is None
    finally:
        await service.close()


async def test_codex_login_disconnect_is_failed_without_waiting_for_deadline(manager):
    service = manager("disconnected")
    try:
        login = await service.login("codex")
        assert (await finished(service, login["id"]))["status"] == "failed"
    finally:
        await service.close()


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_login_duplicate_is_idempotent_and_blocks_concurrent_runs(manager, provider):
    service = manager("waiting")
    try:
        login, duplicate = await asyncio.gather(service.login(provider), service.login(provider))
        assert login["id"] == duplicate["id"] and duplicate["reused"] is True
        assert service.login_busy
        other = "claude-code" if provider == "codex" else "codex"
        with pytest.raises(NativeConnectionError, match="current sign-in"):
            await service.login(other)
        with pytest.raises(NativeConnectionError, match="sign-in is active"):
            await service.start(provider, "This must not run", model="some-model")
        assert (await service.cancel_login(login["id"]))["status"] == "cancelled"
        assert not service.login_busy
        assert service.login_status(login["id"])["url"] is None
    finally:
        await service.close()


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_login_timeout_cleans_up_native_process_and_cancels_codex(
    manager, tmp_path, monkeypatch, provider
):
    monkeypatch.setattr(auth, "LOGIN_SECONDS", 0.1)
    service = manager("waiting")
    try:
        login = await service.login(provider)
        assert (await finished(service, login["id"]))["status"] == "timed_out"
        if provider == "codex":
            calls = invocations(tmp_path)
            assert any(row.get("method") == "account/login/cancel" for row in calls)
        else:
            await asyncio.sleep(0.6)
            assert not (tmp_path / "orphan.txt").exists()
    finally:
        await service.close()


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_immediate_cancellation_and_shutdown_leave_no_login_process(manager, provider):
    service = manager("waiting")
    login = await service.login(provider)
    # Deliberately do not yield between creation and cancellation of the monitor task.
    cancelled = await service.cancel_login(login["id"])
    assert cancelled["status"] == "cancelled" and not service.login_busy
    assert service.logins[login["id"]].rpc is None
    assert service.logins[login["id"]].process is None
    next_login = await service.login(provider)
    assert next_login["id"] != login["id"]
    await service.close()
    assert service.login_status(next_login["id"])["status"] == "cancelled"
    assert not service.login_busy


async def test_claude_login_does_not_inherit_api_or_oauth_token_environment(
    manager, tmp_path, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "SECRET")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "SECRET")
    service = manager()
    try:
        login = await service.login("claude-code")
        await finished(service, login["id"])
        call = invocations(tmp_path)[0]
        assert call["key"] is None and call["token"] is None
    finally:
        await service.close()


@pytest.mark.parametrize(
    "url",
    [
        "https://auth.openai.com:bad/authorize",
        "https://auth.openai.com:444/authorize",
        "https://auth.openai.com/authorize#access_token=SECRET",
        "https://auth.openai.com/authorize?ACCESS_TOKEN=SECRET",
        "https://auth.openai.com/authorize?authorization=SECRET",
        "https://auth.openai.com@evil.example/authorize",
        "https://auth.openai.com/authorize\n?state=test",
        None,
    ],
)
def test_only_official_codex_browser_urls_are_exposed(url):
    with pytest.raises(NativeConnectionError, match="unsupported login URL"):
        auth.codex_login_url(url)


async def test_invalid_login_id_never_mutates_native_authentication(manager):
    service = manager()
    try:
        with pytest.raises(ValueError, match="Unknown sign-in"):
            service.login_status("missing")
        with pytest.raises(ValueError, match="Unknown sign-in"):
            await service.cancel_login("missing")
        assert not service.logins
    finally:
        await service.close()
