"""Process groups get SIGTERM and a short grace before SIGKILL, without slowing clean exits."""

import asyncio
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from smok.process import TERMINATE_GRACE_SECONDS, capture, terminate_process_group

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
