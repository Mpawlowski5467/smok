import asyncio
import base64
import io
import json
from contextlib import aclosing
from dataclasses import replace

import httpx
import pytest
from PIL import Image as PillowImage

from smok.images import Image
from smok.models.base import ModelError
from smok.models.ollama import OllamaAdapter, chat_url, serialize_messages
from smok.models.profiles import resolve_model
from smok.types import Event, Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec


def config(**changes):
    return replace(resolve_model("ollama/test"), adapter="ollama", **changes)


def ndjson(*events):
    return b"".join(json.dumps(event).encode() + b"\n" for event in events)


def call(index=0, *, arguments=None):
    return {
        "function": {
            "index": index,
            "name": "read_file",
            "arguments": arguments or {"path": "a.py"},
        }
    }


def finished(**changes):
    return {
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 42,
        "eval_count": 9,
        **changes,
    }


async def events_for(raw, *, selected=None, requests=None, status=200):
    async def handler(request):
        if requests is not None:
            requests.append(request)
        return httpx.Response(status, content=raw)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return [
            event
            async for event in OllamaAdapter(selected or config(), client).stream(
                "System", [Message("user", [Text("Inspect")])], []
            )
        ]


async def test_native_request_really_sets_the_working_context_and_output_allowance():
    requests = []
    events = await events_for(
        ndjson({"message": {"content": "Hello"}}, finished()),
        selected=config(context_window=65536, max_output_tokens=8192),
        requests=requests,
    )
    payload = json.loads(requests[0].content)
    assert str(requests[0].url) == "http://127.0.0.1:11434/api/chat"
    assert payload["options"] == {"num_ctx": 65536, "num_predict": 8192}
    assert payload["messages"][0] == {"role": "system", "content": "System"}
    assert "think" not in payload
    assert events[-1] == Event("stop", {"reason": "stop"})
    assert next(e for e in events if e.type == "usage").data["input_tokens"] == 42


async def test_tools_wait_for_completion_and_thinking_survives_next_request():
    first = await events_for(
        ndjson(
            {"message": {"thinking": "private reasoning"}},
            {"message": {"content": "Inspecting", "tool_calls": [call()]}},
            finished(),
        )
    )
    assert first[-1].data["reason"] == "tool_calls"
    state = ProviderState(**next(e.data for e in first if e.type == "provider_state"))
    tool = ToolCall(**next(e.data for e in first if e.type == "tool_call"))
    assert all(
        "private reasoning" not in str(e.data)
        for e in first
        if e.type not in {"provider_state", "reasoning_delta"}
    )
    assert next(e.data for e in first if e.type == "reasoning_delta") == {
        "text": "private reasoning",
        "kind": "reasoning",
    }
    messages = [
        Message("assistant", [Text("Inspecting"), state, tool]),
        Message("user", [ToolResult(tool.id, "contents")]),
    ]
    payload = serialize_messages("System", messages, config=config())
    assert payload[1]["thinking"] == "private reasoning"
    assert payload[1]["tool_calls"][0]["function"]["arguments"] == {"path": "a.py"}
    assert payload[2] == {"role": "tool", "tool_name": "read_file", "content": "contents"}
    other_route = serialize_messages(
        "System", messages, config=config(base_url="http://localhost:11435/v1")
    )
    assert "thinking" not in other_route[1]
    with pytest.raises(ModelError, match="differs"):
        serialize_messages(
            "System", [Message("assistant", [Text("Changed"), state, tool])], config=config()
        )


@pytest.mark.parametrize(
    "suffix",
    [
        b"",
        ndjson({"done": "yes"}),
        ndjson(finished(prompt_eval_count=True)),
        ndjson(finished(prompt_eval_count=1, prompt_eval_cached_count=5)),
        ndjson(finished(done_reason="unsupported")),
        b"not-json\n",
        ndjson({"error": "secret internal prompt"}),
        ndjson(finished(), {"message": {"content": "after done"}}),
    ],
)
async def test_invalid_or_incomplete_streams_never_expose_tools(suffix):
    raw = ndjson({"message": {"tool_calls": [call()]}}) + suffix
    captured = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=raw))
    ) as client:
        with pytest.raises(ModelError) as error:
            async for event in OllamaAdapter(config(), client).stream("System", [], []):
                captured.append(event)
    assert not any(event.type == "tool_call" for event in captured)
    assert "secret internal prompt" not in str(error.value)


@pytest.mark.parametrize(
    "bad_call",
    [
        {"function": {"index": True, "name": "read_file", "arguments": {}}},
        {"function": {"index": 256, "name": "read_file", "arguments": {}}},
        {"function": {"name": "read_file", "arguments": '{"path":"a.py"}'}},
        {"function": {"name": "read_file", "arguments": [1]}},
        {"function": {"name": "", "arguments": {}}},
    ],
)
async def test_malformed_tool_shapes_fail_before_any_execution(bad_call):
    with pytest.raises(ModelError, match="no tools"):
        await events_for(ndjson({"message": {"tool_calls": [bad_call]}}, finished()))


async def test_duplicate_tool_indices_are_not_merged_or_executed_twice():
    with pytest.raises(ModelError, match="no tools"):
        await events_for(ndjson({"message": {"tool_calls": [call(), call()]}}, finished()))
    good = await events_for(ndjson({"message": {"tool_calls": [call(0), call(1)]}}, finished()))
    calls = [e for e in good if e.type == "tool_call"]
    assert len(calls) == 2 and calls[0].data["id"] != calls[1].data["id"]


async def test_output_limit_does_not_execute_a_truncated_tool_call():
    events = await events_for(
        ndjson({"message": {"tool_calls": [call()]}}, finished(done_reason="length"))
    )
    assert not any(e.type == "tool_call" for e in events)
    assert events[-1] == Event("stop", {"reason": "length"})


async def test_http_error_does_not_leak_provider_body():
    with pytest.raises(ModelError, match="HTTP 400") as error:
        await events_for(b"private prompt or credential", status=400)
    assert "private" not in str(error.value)


async def test_oversized_line_is_bounded_before_json_decoding():
    with pytest.raises(ModelError, match="oversized"):
        await events_for(b"x" * (1_048_576 + 1))


class WaitingStream(httpx.AsyncByteStream):
    def __init__(self):
        self.closed = False

    async def __aiter__(self):
        yield ndjson({"message": {"content": "Started"}})
        await asyncio.Future()

    async def aclose(self):
        self.closed = True


async def test_stopping_consumer_closes_the_native_http_stream():
    body = WaitingStream()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=body))
    ) as client:
        async with aclosing(OllamaAdapter(config(), client).stream("System", [], [])) as stream:
            assert (await anext(stream)).type == "text_delta"
        assert body.closed


def test_endpoint_preserves_configured_prefix_and_query_without_double_v1():
    assert (
        chat_url("http://localhost:11434/prefix/v1?route=a")
        == "http://localhost:11434/prefix/api/chat?route=a"
    )


def test_vision_messages_use_raw_base64_without_fetching_image_urls():
    buffer = io.BytesIO()
    PillowImage.new("RGB", (2, 2), "red").save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode()
    messages = serialize_messages(
        "System",
        [Message("user", [Text("Describe"), Image("image/png", encoded)])],
        config=config(),
    )
    assert messages[-1] == {"role": "user", "content": "Describe", "images": [encoded]}


def test_assistant_text_deltas_preserve_the_exact_original_text():
    messages = serialize_messages(
        "System", [Message("assistant", [Text("Before"), Text("After")])], config=config()
    )
    assert messages[-1]["content"] == "BeforeAfter"


@pytest.mark.parametrize(
    "effort, expected", [("none", False), ("low", "low"), ("medium", "medium"), ("high", "high")]
)
async def test_explicit_reasoning_option_uses_native_think_field(effort, expected):
    requests = []
    await events_for(
        ndjson(finished()), selected=config(reasoning_effort=effort), requests=requests
    )
    assert json.loads(requests[0].content)["think"] == expected


async def test_native_tool_schema_is_transmitted_without_execution():
    requests = []

    async def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, content=ndjson(finished()))

    tool = ToolSpec("read_file", "Read project text", {"type": "object"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        _ = [event async for event in OllamaAdapter(config(), client).stream("System", [], [tool])]
    assert requests[0]["tools"] == [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
    ]


@pytest.mark.parametrize("arguments", ['{"path": ', "[1]", ""])
def test_an_earlier_call_with_broken_arguments_does_not_block_the_chat(arguments):
    messages = [
        Message("assistant", [ToolCall("a", "read_file", arguments)]),
        Message("user", [ToolResult("a", "The arguments were not valid JSON.", True)]),
    ]
    sent = serialize_messages("System", messages, config=config())
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == {}


@pytest.mark.parametrize("missing", ["prompt_eval_count", "eval_count"])
async def test_a_counter_that_ollama_leaves_out_keeps_the_answer(missing):
    last = finished(prompt_eval_cached_count=7)
    del last[missing]
    events = await events_for(ndjson({"message": {"content": "Hello"}}, last))
    usage = next(event.data for event in events if event.type == "usage")
    assert [event.data["text"] for event in events if event.type == "text_delta"] == ["Hello"]
    # What was read from the cache was read in any case.
    expected = (7, 9) if missing == "prompt_eval_count" else (42, 0)
    assert (usage["input_tokens"], usage["output_tokens"]) == expected
