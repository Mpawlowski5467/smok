"""Real SDK server whose first call per marker hangs or exits; never contacts a service."""

import asyncio
import os
from pathlib import Path

from mcp.server import MCPServer

server = MCPServer("Smok flaky fixture", log_level="ERROR")


def earlier_attempts(marker):
    """Record this attempt's PID in the workspace and return how many came before it."""
    path = Path(marker)
    earlier = len(path.read_text().splitlines()) if path.exists() else 0
    with path.open("a") as stream:
        stream.write(f"{os.getpid()}\n")
    return earlier


@server.tool()
async def lookup(marker: str) -> str:
    """Hang on the first attempt, then answer."""
    if not earlier_attempts(marker):
        await asyncio.sleep(60)
    return "recovered"


@server.tool()
async def crash(marker: str) -> str:
    """Exit the server process on the first attempt, then answer."""
    if not earlier_attempts(marker):
        os._exit(1)
    return "recovered"


if __name__ == "__main__":
    server.run()
