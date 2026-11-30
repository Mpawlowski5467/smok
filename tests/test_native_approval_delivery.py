"""An approval decision that cannot reach the native CLI fails the run instead of hanging it."""

import asyncio
import sys
from types import SimpleNamespace

import pytest

from smok.connections import ExternalConnections, NativeConnectionError
from smok.connections.service import Run

# A minimal Codex app-server. After asking for approval it stops reading decisions
# but keeps running with its output open, so the reader never sees an end of stream.
FAKE = r"""
import json, os, sys, time
args = sys.argv[1:]
def emit(data):
    print(json.dumps(data), flush=True)
if '--version' in args:
    print('codex-cli 0.162.0')
    sys.exit(0)
if '--help' in args:
    print('--ignore-rules --ignore-user-config --sandbox --json --ephemeral')
    sys.exit(0)
if args[:3] == ['debug', 'models', '--bundled']:
    emit({'models': [{'slug': 'native-model', 'display_name': 'Native', 'visibility': 'list'}]})
    sys.exit(0)
config = {'mcp_servers': {}}
for index, argument in enumerate(args):
    if argument == '-c':
        key, value = args[index + 1].split('=', 1)
        target = config
        for part in key.split('.')[:-1]:
            target = target.setdefault(part, {})
        target[key.split('.')[-1]] = json.loads(value)
for line in sys.stdin:
    data = json.loads(line)
    method, identifier = data.get('method'), data.get('id')
    if method == 'initialize':
        emit({'id': identifier, 'result': {'userAgent': 'fake'}})
    elif method == 'account/read':
        emit({'id': identifier, 'result': {'account': {'type': 'chatgpt', 'email': 'a@b.example'}}})
    elif method == 'config/read':
        emit({'id': identifier, 'result': {'config': config}})
    elif method == 'model/list':
        emit({'id': identifier, 'result': {'nextCursor': None, 'data': [
            {'id': 'native-model', 'model': 'native-model', 'isDefault': True}]}})
    elif method == 'thread/start':
        emit({'id': identifier, 'result': {'thread': {'id': 'thread-1'}}})
    elif method == 'turn/start':
        emit({'id': identifier, 'result': {'turn': {'id': 'turn-1'}}})
        emit({'method': 'turn/started', 'params': {
            'threadId': 'thread-1', 'turn': {'id': 'turn-1'}}})
        emit({'id': 'server-approval-1', 'method': 'item/commandExecution/requestApproval',
              'params': {'threadId': 'thread-1', 'turnId': 'turn-1', 'itemId': 'item-1',
                         'command': 'python -m unittest', 'cwd': os.getcwd(),
                         'reason': 'Run project checks'}})
        os.close(0)
        time.sleep(120)
"""


async def wait_for(condition):
    async with asyncio.timeout(8):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def test_broken_pipe_fails_the_run_promptly_with_a_clear_state(tmp_path):
    script = tmp_path / "native.py"
    script.write_text(FAKE)
    service = ExternalConnections(
        tmp_path, executables={"codex": [sys.executable, "-u", str(script)]}
    )
    try:
        started = await service.start(
            "codex", "Run checks", model="native-model", permission="workspace-write", seconds=600
        )
        run = service.runs[started["id"]]
        await wait_for(lambda: run.status != "running" and run.status != "starting")
        assert run.status == "awaiting_approval", run.snapshot()
        approval = run.snapshot()["approvals"][0]
        # The CLI closed its input; wait until the transport has noticed the broken pipe.
        await wait_for(lambda: run.rpc.lines.process.stdin.is_closing())
        events_before = run.cursor
        with pytest.raises(NativeConnectionError, match="approval decision") as raised:
            await service.approve(run.id, approval["id"], "accept")
        assert not isinstance(raised.value.__cause__, NativeConnectionError)
        # Far below the 600 second task limit: the run ends as soon as the loop turns.
        async with asyncio.timeout(5):
            await run.task
        result = service.snapshot(run.id)
        assert result["status"] == "failed"
        assert "stopped before it received this approval decision" in result["error"]
        assert not service.busy
        recorded = [row["type"] for row in service.events(run.id, events_before)["events"]]
        assert "approval_resolved" not in recorded
        with pytest.raises(ValueError, match="no longer pending"):
            await service.approve(run.id, approval["id"], "accept")
    finally:
        await service.close()


def pending_run(service, send):
    failures = []
    run = Run("codex", "native-model", "workspace-write", status="awaiting_approval")
    run.rpc = SimpleNamespace(lines=SimpleNamespace(send=send), fail=failures.append)
    run.pending["approval"] = "native-request-1"
    run.approvals["approval"] = {"id": "approval", "command": "python -m unittest"}
    service.runs[run.id] = run
    return run, failures


async def test_approval_stays_recorded_until_delivered_and_is_answered_once(tmp_path):
    service = ExternalConnections(tmp_path)
    delivered, sent = asyncio.Event(), []

    async def send(message):
        sent.append(message)
        await delivered.wait()

    run, failures = pending_run(service, send)
    first = asyncio.create_task(service.approve(run.id, "approval", "accept"))
    await wait_for(lambda: sent)
    # Still visible while the decision is on its way, yet a second answer is refused.
    assert service.snapshot(run.id)["approvals"] == [run.approvals["approval"]]
    assert service.snapshot(run.id)["status"] == "awaiting_approval"
    with pytest.raises(ValueError, match="no longer pending"):
        await service.approve(run.id, "approval", "decline")
    delivered.set()
    result = await first
    assert result["approvals"] == [] and result["status"] == "running"
    assert sent == [{"id": "native-request-1", "result": {"decision": "accept"}}]
    assert not failures and not run.pending and not run.answering


@pytest.mark.parametrize("failure", [BrokenPipeError, ConnectionResetError, RuntimeError])
async def test_failed_delivery_keeps_the_record_and_reports_the_connection(tmp_path, failure):
    service = ExternalConnections(tmp_path)

    async def send(_message):
        raise failure("PRIVATE-NATIVE-DETAIL")

    run, failures = pending_run(service, send)
    with pytest.raises(NativeConnectionError, match="approval decision") as raised:
        await service.approve(run.id, "approval", "decline")
    assert "PRIVATE-NATIVE-DETAIL" not in str(raised.value)
    assert failures == [raised.value]
    assert run.pending == {"approval": "native-request-1"} and "approval" in run.approvals
    assert not run.answering
    assert not any(row["type"] == "approval_resolved" for row in run.history)


async def test_cancelled_delivery_leaves_the_approval_answerable(tmp_path):
    service = ExternalConnections(tmp_path)
    started = asyncio.Event()

    async def send(_message):
        started.set()
        await asyncio.Event().wait()

    run, failures = pending_run(service, send)
    attempt = asyncio.create_task(service.approve(run.id, "approval", "accept"))
    await started.wait()
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    assert run.pending == {"approval": "native-request-1"} and not run.answering
    assert not failures and run.status == "awaiting_approval"
