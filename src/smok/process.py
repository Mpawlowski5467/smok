"""Bounded subprocess capture and process-group cleanup for local tools."""

import asyncio
import contextlib
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessResult:
    code: int
    output: bytes
    truncated: bool
    timed_out: bool
    elapsed_seconds: float = 0
    first_output_seconds: float | None = None


TERMINATE_GRACE_SECONDS = 1.0


async def _group_gone(process, seconds):
    """Wait briefly for a signalled group; True once no member is left."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    if process.returncode is None:
        try:
            await asyncio.wait_for(process.wait(), seconds)
        except TimeoutError:
            return False
    pause = 0.002
    while True:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass  # macOS reports a group that only holds unreaped members this way.
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(pause, remaining))
        pause = min(pause * 2, 0.05)


async def terminate_process_group(process, *, grace=TERMINATE_GRACE_SECONDS):
    """Clean up a launched group even if its leader has already exited.

    Members first receive SIGTERM and a short grace to flush output and remove
    their own temporary state. A group that is already gone, or leaves at once,
    costs no waiting; whatever remains after the grace is killed.
    """
    asked = False
    if grace > 0:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGTERM)
            asked = True
    gone = False
    try:
        gone = asked and await _group_gone(process, grace)
    finally:
        if not gone:
            # Also reached when this cleanup is itself cancelled during the grace.
            ignored = (ProcessLookupError, PermissionError) if asked else (ProcessLookupError,)
            with contextlib.suppress(*ignored):
                os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


async def capture(
    argv: list[str],
    root: Path,
    *,
    seconds: float = 30,
    limit: int = 24_000,
    input_data: bytes | None = None,
    env: dict[str, str] | None = None,
) -> ProcessResult:
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=root,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    output = bytearray()
    total = 0
    first_output = None

    async def drain():
        nonlocal total, first_output
        assert process.stdout is not None
        while chunk := await process.stdout.read(8192):
            if first_output is None:
                first_output = time.monotonic() - started
            total += len(chunk)
            output.extend(chunk[: max(0, limit - len(output))])

    reader = asyncio.create_task(drain())

    async def feed():
        if process.stdin is not None:
            try:
                process.stdin.write(input_data or b"")
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

    writer = asyncio.create_task(feed())
    timed_out = False
    try:
        async with asyncio.timeout(seconds):
            await process.wait()
            await reader
            await writer
    except TimeoutError:
        timed_out = True
    finally:
        await terminate_process_group(process)
        if not reader.done():
            reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        if not writer.done():
            writer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await writer
    return ProcessResult(
        process.returncode,
        bytes(output),
        total > len(output),
        timed_out,
        time.monotonic() - started,
        first_output,
    )
