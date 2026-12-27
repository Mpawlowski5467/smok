"""Deterministic, disposable server for browser integration tests. Never uses a provider."""

import json
import os
import tempfile
from pathlib import Path

import uvicorn
from test_gui import Model

from smok.gui.server import create_app
from smok.gui.service import Service
from smok.types import Event, RuntimeHint, Text, ToolResult

NOTES = "".join(f"note {index}\n" for index in range(1, 41))
TIDIED = (
    NOTES.replace("note 3\n", "note three\n")
    .replace("note 20\n", "note twenty\n")
    .replace("note 38\n", "note thirty-eight\n")
)


class BrowserModel(Model):
    """Adds deterministic check and partial-approval tasks."""

    async def stream(self, system, messages, tools):
        blocks = [block for message in messages for block in message.content]
        # Match the most recent request, even on a retry in the same chat.
        request = next(
            (
                i
                for i, block in reversed(list(enumerate(blocks)))
                if isinstance(block, Text) and not isinstance(block, RuntimeHint)
            ),
            None,
        )
        if request is not None and "required checks fixture" in blocks[request].text:
            if not any(isinstance(b, ToolResult) for b in blocks[request + 1 :]):
                yield Event(
                    "tool_call",
                    {
                        "id": "fixture-check",
                        "name": "run_shell",
                        "arguments": json.dumps({"command": "printf checked"}),
                    },
                )
                yield Event("stop", {"reason": "tool_calls"})
            else:
                yield Event("text_delta", {"text": "Fixture check finished."})
                yield Event("stop", {"reason": "stop"})
            return
        if not any(isinstance(b, Text) and "three-part tidy" in b.text for b in blocks):
            async for event in super().stream(system, messages, tools):
                yield event
            return
        done = sum(isinstance(block, ToolResult) for block in blocks)
        if done == 0:
            call = {"id": "read-notes", "name": "read_file", "arguments": '{"path":"notes.txt"}'}
        elif done == 1:
            arguments = json.dumps({"path": "notes.txt", "content": TIDIED})
            call = {"id": "tidy-notes", "name": "write_file", "arguments": arguments}
        else:
            call = None
            yield Event("text_delta", {"text": "Tidy applied as approved."})
        if call:
            yield Event("tool_call", call)
        yield Event("usage", {"input_tokens": 40, "output_tokens": 8})
        yield Event("stop", {"reason": "tool_calls" if call else "stop"})


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory(prefix="smok-browser-") as directory,
        tempfile.TemporaryDirectory(prefix="smok-browser-data-") as data,
    ):
        os.environ["SMOK_PROJECTS_DATA"] = data
        root = Path(directory).resolve()
        (root / "hello.py").write_text("before\n")
        (root / "notes.txt").write_text(NOTES)
        service = Service(root, factory=BrowserModel, model="local/gui-test")
        app = create_app(
            root, service=service, token="browser-test", origin="http://127.0.0.1:38765"
        )

        async def fixture_catalog(*, refresh=False):
            # Main-screen discovery must not inspect the developer's local servers
            # or authenticated accounts during unrelated browser tests.
            return {
                "models": [
                    {
                        "selector": row["name"],
                        "name": row["name"],
                        "model": row["model"],
                        "label": row["name"],
                        "provider": row["name"].partition("/")[0],
                        "provider_label": "Test models",
                        "engine": "smok",
                        "source": "saved",
                        "available": True,
                        "local": row["local"],
                        "selectable": True,
                    }
                    for row in service.config.view()["models"]
                ],
                "sources": [],
                "updated_at": "fixture",
            }

        service.model_catalog.view = fixture_catalog
        uvicorn.run(app, host="127.0.0.1", port=38765, log_level="warning", access_log=False)
