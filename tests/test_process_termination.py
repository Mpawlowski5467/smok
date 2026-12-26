"""Process groups get SIGTERM and a short grace before SIGKILL, without slowing clean exits."""

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from smok.process import TERMINATE_GRACE_SECONDS, capture, terminate_process_group
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry

# Writes "ready" once its SIGTERM behaviour is installed. mode: clean | ignore.
MEMBER = r"""
import pathlib, signal, sys, time
mode, name = sys.argv[1:3]
def clean(*_):
    pathlib.Path(name + '.cleaned').write_text('cleaned')
    sys.exit(0)
signal.signal(signal.SIGTERM, clean if mode == 'clean' else signal.SIG_IGN)
pathlib.Path(name + '.ready').write_text(str(__import__('os').getpid()))
time.sleep(120)
"""
# Starts one member in its own group, then exits without waiting for it.
LEADER = r"""
import subprocess, sys
subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], sys.argv[3]],
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
"""


def process_dead(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:  # Linux can briefly show an adopted child as a zombie.
        return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z")
    except FileNotFoundError:
        return False


async def ready(path):
    async with asyncio.timeout(8):
        while not path.exists() or not path.read_text():  # noqa: ASYNC110
            await asyncio.sleep(0.005)
    return int(path.read_text())


async def member(tmp_path, mode):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", MEMBER, mode, str(tmp_path / "member"), start_new_session=True
    )
    await ready(tmp_path / "member.ready")
    return process


async def orphaned(tmp_path, mode):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", LEADER, MEMBER, mode, str(tmp_path / "member"), start_new_session=True
    )
    assert await asyncio.wait_for(process.wait(), 8) == 0
    return process, await ready(tmp_path / "member.ready")


async def test_cooperative_process_is_asked_first_and_cleans_up(tmp_path):
    process = await member(tmp_path, "clean")
    started = time.monotonic()
    await terminate_process_group(process)
    assert time.monotonic() - started < TERMINATE_GRACE_SECONDS
    assert (tmp_path / "member.cleaned").read_text() == "cleaned"
    assert process.returncode == 0  # Its own exit, not a kill.


async def test_process_ignoring_the_request_is_killed_after_the_grace(tmp_path):
    process = await member(tmp_path, "ignore")
    started = time.monotonic()
    await terminate_process_group(process, grace=0.2)
    elapsed = time.monotonic() - started
    assert 0.2 <= elapsed < 3
    assert process.returncode == -signal.SIGKILL


async def test_zero_grace_kills_immediately(tmp_path):
    process = await member(tmp_path, "clean")
    await terminate_process_group(process, grace=0)
    assert process.returncode == -signal.SIGKILL
    assert not (tmp_path / "member.cleaned").exists()


async def test_exited_group_costs_no_grace(tmp_path):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "pass", start_new_session=True
    )
    await process.wait()
    started = time.monotonic()
    for _ in range(20):
        await terminate_process_group(process)
    assert time.monotonic() - started < 0.2
    started = time.monotonic()
    result = await capture(["/bin/sh", "-c", "echo done"], tmp_path)
    assert result.output == b"done\n" and result.code == 0 and not result.timed_out
    # A full grace period would not fit in this bound.
    assert time.monotonic() - started < TERMINATE_GRACE_SECONDS


@pytest.mark.parametrize("mode", ["clean", "ignore"])
async def test_descendant_left_by_an_exited_leader_is_still_stopped(tmp_path, mode):
    process, child = await orphaned(tmp_path, mode)
    try:
        started = time.monotonic()
        await terminate_process_group(process, grace=0.3)
        elapsed = time.monotonic() - started
        async with asyncio.timeout(5):
            while not process_dead(child):  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        if mode == "clean":
            assert (tmp_path / "member.cleaned").exists()
        else:
            assert elapsed >= 0.3
    finally:
        if not process_dead(child):
            os.kill(child, signal.SIGKILL)


async def test_cancelled_cleanup_still_kills_the_group(tmp_path):
    process = await member(tmp_path, "ignore")
    cleanup = asyncio.create_task(terminate_process_group(process, grace=30))
    await asyncio.sleep(0.05)
    assert process.returncode is None
    cleanup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cleanup
    assert await asyncio.wait_for(process.wait(), 5) == -signal.SIGKILL


async def test_timed_out_capture_lets_the_command_clean_up(tmp_path):
    started = time.monotonic()
    result = await capture(
        [sys.executable, "-c", MEMBER, "clean", str(tmp_path / "member")], tmp_path, seconds=2
    )
    assert result.timed_out
    assert (tmp_path / "member.cleaned").exists()
    assert time.monotonic() - started < 2 + TERMINATE_GRACE_SECONDS


def deny_signals(monkeypatch, times=None):
    """Fail os.killpg like macOS does for exited members: the first `times` calls, or all."""
    real, denied = os.killpg, []

    def killpg(group, number):
        if times is None or len(denied) < times:
            denied.append(number)
            raise PermissionError(1, "Operation not permitted")
        real(group, number)

    monkeypatch.setattr(os, "killpg", killpg)
    return denied


def exited_member(group):
    """Add a member that has exited but stays unreaped: its parent is this test."""
    child = subprocess.Popen(["/bin/sh", "-c", "exit 0"], process_group=group)
    state = ["ps", "-o", "stat=", "-p", str(child.pid)]
    deadline = time.monotonic() + 8
    while not subprocess.run(state, capture_output=True, text=True).stdout.startswith("Z"):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    return child


@pytest.mark.parametrize("code", [0, 7])
async def test_finished_command_keeps_its_result_when_signals_are_denied(
    tmp_path, monkeypatch, code
):
    denied = deny_signals(monkeypatch, times=3)
    result = await capture(["/bin/sh", "-c", f"printf out; exit {code}"], tmp_path)
    assert (result.output, result.code, result.timed_out) == (b"out", code, False)
    assert denied == [signal.SIGTERM] * 3  # It asked again and never had to kill.


async def test_finished_job_keeps_its_result_when_signals_are_denied(tmp_path, monkeypatch):
    tools = ToolRegistry(Workspace(tmp_path))
    try:
        deny_signals(monkeypatch, times=3)
        await tools.jobs.start("printf out; exit 7")
        (job,) = tools.jobs.jobs.values()
        await asyncio.wait_for(job["task"], 8)
        assert (job["status"], job["exit_code"], bytes(job["output"])) == ("finished", 7, b"out")
        assert tools.shell_evidence[-1]["output"] == "out"
    finally:
        await tools.close()


@pytest.mark.parametrize("grace", [0, 0.1])
@pytest.mark.parametrize("denied", [False, True])
async def test_group_of_exited_unreaped_members_is_not_a_failure(monkeypatch, denied, grace):
    # macOS denies every signal to such a group by itself; elsewhere only the fake does.
    leader = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "input()", stdin=asyncio.subprocess.PIPE, process_group=0
    )
    exited = exited_member(leader.pid)
    try:
        await leader.communicate(b"\n")
        if denied:
            deny_signals(monkeypatch)
        await terminate_process_group(leader, grace=grace)
        assert leader.returncode == 0
    finally:
        exited.wait()


@pytest.mark.parametrize("grace, code", [(5, 0), (0, -signal.SIGKILL)])
async def test_living_group_is_still_stopped_after_a_denied_signal(
    tmp_path, monkeypatch, grace, code
):
    process = await member(tmp_path, "clean")
    denied = deny_signals(monkeypatch, times=1)
    started = time.monotonic()
    await terminate_process_group(process, grace=grace)
    assert time.monotonic() - started < 3  # Asked again at once, not after the grace.
    assert len(denied) == 1
    assert process.returncode == code
    assert (tmp_path / "member.cleaned").exists() == (code == 0)


@pytest.mark.parametrize("grace", [0, 0.1])
async def test_living_group_that_cannot_be_signalled_is_reported(tmp_path, monkeypatch, grace):
    process = await member(tmp_path, "clean")
    try:
        with monkeypatch.context() as patch:
            deny_signals(patch)
            with pytest.raises(PermissionError, match=f"process in group {process.pid}"):
                await terminate_process_group(process, grace=grace)
        assert process.returncode is None
    finally:
        await terminate_process_group(process, grace=0)


async def test_denied_signal_is_reported_when_the_members_cannot_be_listed(monkeypatch):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "pass", start_new_session=True
    )
    await process.wait()
    deny_signals(monkeypatch)

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(subprocess, "run", unavailable)
    with pytest.raises(PermissionError):
        await terminate_process_group(process, grace=0)
