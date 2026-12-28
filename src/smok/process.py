"""Bounded subprocess capture and process-group cleanup for local tools."""

import asyncio
import contextlib
import os
import signal
import subprocess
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
    errors: bytes = b""  # Standard error, when it was captured on its own.


TERMINATE_GRACE_SECONDS = 1.0


def _has_living_member(group):
    """Whether a member of the group is still running; if that is unknown, say yes."""
    try:
        listing = subprocess.run(
            ["ps", "-A", "-o", "pgid=", "-o", "stat="],
            env={"PATH": os.defpath},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    rows = (line.split() for line in listing.splitlines())
    states = [row[1] for row in rows if len(row) == 2 and row[0] == str(group)]
    # Z and X have exited; macOS marks a member that is on its way out with E.
    return any(state[0] not in "ZX" and "E" not in state for state in states)


async def _group_left(process, seconds):
    """Ask a group to exit and wait briefly; True once no member is left."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    pause = 0.002
    asked = False
    while True:
        try:
            os.killpg(process.pid, 0 if asked else signal.SIGTERM)
            asked = True
        except ProcessLookupError:
            return True
        except PermissionError:
            pass  # macOS reports a group that only holds unreaped members this way.
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        if asked and process.returncode is None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), remaining)
        else:
            await asyncio.sleep(min(pause, remaining))
            pause = min(pause * 2, 0.05)


async def _kill_group(process):
    """Kill what is left of a group; an error means that a living member remains."""
    for last_try in (False, True):
        try:
            os.killpg(process.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except PermissionError as exc:
            # Either every member has exited and waits to be reaped (macOS), or a
            # living one belongs to another user. Only the second is a failure.
            if not await asyncio.to_thread(_has_living_member, process.pid):
                return
            if last_try:
                raise PermissionError(
                    exc.errno, f"Could not stop every process in group {process.pid}"
                ) from exc


async def terminate_process_group(process, *, grace=TERMINATE_GRACE_SECONDS):
    """Clean up a launched group even if its leader has already exited.

    Members first receive SIGTERM and a short grace to flush output and remove
    their own temporary state. A group that is already gone, or leaves at once,
    costs no waiting; whatever remains after the grace is killed. Raises
    PermissionError if a member is still running and may not be signalled.
    """
    gone = False
    try:
        gone = grace > 0 and await _group_left(process, grace)
    finally:
        if not gone:
            # Also reached when this cleanup is itself cancelled during the grace.
            await _kill_group(process)
    await process.wait()


async def capture(
    argv: list[str],
    root: Path,
    *,
    seconds: float = 30,
    limit: int = 24_000,
    input_data: bytes | None = None,
    env: dict[str, str] | None = None,
    separate: bool = False,
) -> ProcessResult:
    """Run to the end or the deadline. `separate` keeps standard error out of the output."""
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=root,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE if separate else asyncio.subprocess.STDOUT,
        stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    output, errors = bytearray(), bytearray()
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

    async def drain_errors():
        assert process.stderr is not None
        while chunk := await process.stderr.read(8192):
            errors.extend(chunk[: max(0, 24_000 - len(errors))])

    async def read():
        await asyncio.gather(drain(), *([drain_errors()] if separate else []))

    reader = asyncio.create_task(read())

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
        bytes(errors),
    )
