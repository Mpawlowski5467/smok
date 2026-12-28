"""A missing or tool-less local model says what to do, without echoing the response body."""

import httpx
import pytest

from smok.models.base import ModelError
from smok.models.ollama import OllamaAdapter
from smok.types import Message, Text, ToolSpec
from tests.test_ollama_adapter import config

TOOL = ToolSpec("read_file", "Read a file.", {"type": "object", "properties": {}})


async def fail(status, tools):
    async def handler(_request):
        return httpx.Response(status, content=b'{"error": "private prompt text"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OllamaAdapter(config(), client)
        with pytest.raises(ModelError) as error:
            _ = [e async for e in adapter.stream("System", [Message("user", [Text("Hi")])], tools)]
    assert "private" not in str(error.value)
    return str(error.value), adapter.config.model


async def test_missing_model_names_the_model_and_the_fix():
    message, model = await fail(404, [])
    assert "HTTP 404" in message and repr(model) in message
    assert f"ollama pull {model}" in message and "ollama list" in message


async def test_rejected_tool_request_points_at_tool_support():
    message, _model = await fail(400, [TOOL])
    assert "HTTP 400" in message and "tool" in message
    plain, _model = await fail(400, [])
    assert "HTTP 400" in plain and "Check model and key" in plain
