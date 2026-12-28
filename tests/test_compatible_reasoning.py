import json
from dataclasses import asdict, replace

import httpx
import pytest

from smok.models.anthropic import serialize_messages as anthropic_messages
from smok.models.base import ModelError
from smok.models.openai_compat import OpenAICompatibleAdapter, serialize_messages
from smok.models.profiles import resolve_model
from smok.types import (
    Message,
    ProviderState,
    Text,
    ToolCall,
    ToolResult,
    messages_from_data,
    messages_to_data,
)


def stream(*, finish="tool_calls", complete=True, reasoning="private-reasoning"):
    chunks = [
        {"choices": [{"delta": {"reasoning_content": reasoning}}]},
        {"choices": [{"delta": {"content": "Inspecting."}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "read_file", "arguments": '{"path":"a"}'},
                            }
                        ]
                    },
                    "finish_reason": finish,
                }
            ]
        },
    ]
    return "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + (
        "data: [DONE]\n\n" if complete else ""
    )


@pytest.mark.parametrize("provider", ["deepseek", "moonshot", "zai"])
async def test_thinking_tool_continuation_survives_resume_and_is_scoped(provider):
    config = replace(resolve_model(provider + "/explicit-test"), key_required=False)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=stream()))
    ) as client:
        events = [e async for e in OpenAICompatibleAdapter(config, client).stream("s", [], [])]
    state = ProviderState(**next(e.data for e in events if e.type == "provider_state"))
    call = ToolCall(**next(e.data for e in events if e.type == "tool_call"))
    messages = [
        Message("assistant", [Text("Inspecting."), call, state]),
        Message("user", [ToolResult("call_1", "file content")]),
    ]
    restored = messages_from_data(messages_to_data(messages, provider_state=True))
    payload = serialize_messages("s", restored, config=config)
    assert payload[1]["reasoning_content"] == "private-reasoning"
    assert payload[1]["tool_calls"][0]["id"] == "call_1"
    assert payload[2]["role"] == "tool"
    for public in [
        messages_to_data(restored),
        messages_to_data(restored, images=False),
        anthropic_messages(restored),
        serialize_messages("s", restored),
        serialize_messages("s", restored, config=replace(config, name="another/model")),
        serialize_messages(
            "s", restored, config=replace(config, base_url="https://another.invalid/v1")
        ),
    ]:
        assert "private-reasoning" not in json.dumps(public)


async def test_incomplete_compatible_reasoning_is_never_persisted_or_executed():
    config = replace(resolve_model("deepseek/test"), key_required=False)
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=stream(complete=False)))
    ) as client:
        with pytest.raises(ModelError):
            async for event in OpenAICompatibleAdapter(config, client).stream("s", [], []):
                events.append(event)
    assert not any(e.type in {"tool_call", "provider_state"} for e in events)


@pytest.mark.parametrize("reasoning", [{"bad": "shape"}, "x" * 1_048_577])
async def test_invalid_compatible_reasoning_cannot_authorize_tools(reasoning):
    config = replace(resolve_model("deepseek/test"), key_required=False)
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=stream(reasoning=reasoning))
        )
    ) as client:
        with pytest.raises(ModelError):
            async for event in OpenAICompatibleAdapter(config, client).stream("s", [], []):
                events.append(event)
    assert not any(e.type in {"tool_call", "provider_state"} for e in events)


def test_compatible_private_shape_cannot_smuggle_unmatched_tool_calls():
    state = ProviderState(
        "openai_compat",
        "deepseek/test",
        "a" * 64,
        [{"type": "assistant", "text": "public", "reasoning_content": "private", "calls": []}],
    )
    data = messages_to_data([Message("assistant", [Text("different"), state])], provider_state=True)
    with pytest.raises(ValueError, match="does not match"):
        messages_from_data(data)
    changed = asdict(state)
    changed["items"][0]["calls"] = [
        {"id": "call", "name": "read_file", "arguments": "{}"},
        {"id": "call", "name": "write_file", "arguments": "{}"},
    ]
    with pytest.raises(ValueError):
        ProviderState(**changed)


def metadata_stream(deltas):
    chunks = [{"choices": [{"index": 0, "delta": delta}]} for delta in deltas]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
    return "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"


async def collect_metadata(provider, deltas):
    config = replace(resolve_model(provider + "/explicit-test"), key_required=False)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=metadata_stream(deltas)))
    ) as client:
        events = [e async for e in OpenAICompatibleAdapter(config, client).stream("s", [], [])]
    state = ProviderState(**next(e.data for e in events if e.type == "provider_state"))
    calls = [ToolCall(**e.data) for e in events if e.type == "tool_call"]
    text = "".join(e.data["text"] for e in events if e.type == "text_delta")
    blocks = ([Text(text)] if text else []) + calls + [state]
    messages = [
        Message("assistant", blocks),
        Message("user", [ToolResult(c.id, "file content") for c in calls]),
    ]
    return config, messages_from_data(messages_to_data(messages, provider_state=True))


@pytest.mark.parametrize("indexed", [False, True])
async def test_gemini_parallel_calls_and_message_signatures_roundtrip_privately(indexed):
    first = {
        "id": "call_first",
        "function": {"name": "read_file", "arguments": '{"path":"a"}'},
        "extra_content": {
            "google": {"thought_signature": "private-tool-signature"},
            "ignored": "do-not-forward",
        },
    }
    second = {"id": "call_second", "function": {"name": "read_file", "arguments": '{"path":"b"}'}}
    if indexed:
        first["index"], second["index"] = 0, 1
    deltas = [
        {"content": "Inspecting.", "tool_calls": [first, second]},
        {"extra_content": {"google": {"thought_signature": "private-message-signature"}}},
    ]
    config, messages = await collect_metadata("gemini", deltas)
    payload = serialize_messages("s", messages, config=config)
    assert payload[1]["extra_content"] == {
        "google": {"thought_signature": "private-message-signature"}
    }
    assert payload[1]["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "private-tool-signature"}
    }
    assert "extra_content" not in payload[1]["tool_calls"][1]
    assert [p["tool_call_id"] for p in payload[2:]] == ["call_first", "call_second"]
    assert "do-not-forward" not in json.dumps(payload)
    for public in [
        messages_to_data(messages),
        anthropic_messages(messages),
        serialize_messages(
            "s", messages, config=replace(config, base_url="https://other.invalid/v1")
        ),
    ]:
        assert "private-" not in json.dumps(public)


async def test_openrouter_reasoning_details_keep_signed_sequence_after_resume():
    details = [
        {
            "type": "reasoning.text",
            "id": "r1",
            "index": 0,
            "format": "anthropic-claude-v1",
            "text": "private-step",
            "signature": None,
        },
        {
            "type": "reasoning.text",
            "id": "r1",
            "index": 0,
            "format": "anthropic-claude-v1",
            "text": " continuation",
            "signature": "private-signature",
        },
        {
            "type": "reasoning.encrypted",
            "id": "r2",
            "index": 1,
            "format": "google-gemini-v1",
            "data": "private-cipher",
        },
    ]
    deltas = [{"reasoning_details": [detail]} for detail in details]
    deltas.append(
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "call_1",
                    "function": {"name": "read_file", "arguments": '{"path":"a"}'},
                }
            ]
        }
    )
    config, messages = await collect_metadata("openrouter", deltas)
    payload = serialize_messages("s", messages, config=config)
    assert payload[1]["reasoning_details"] == details
    assert "reasoning_content" not in payload[1]
    for public in [
        messages_to_data(messages),
        messages_to_data(messages, images=False),
        anthropic_messages(messages),
        serialize_messages("s", messages, config=replace(config, name="openrouter/another")),
    ]:
        assert "private-" not in json.dumps(public)


@pytest.mark.parametrize(
    "delta",
    [
        {"tool_calls": [{"function": {"name": "read_file", "arguments": "{}"}}]},
        {"tool_calls": [{"index": True, "function": {"name": "read_file", "arguments": "{}"}}]},
        {"extra_content": {"google": {"thought_signature": {"bad": "shape"}}}},
        {
            "reasoning_details": [{"type": "unknown", "data": "untrusted"}],
            "tool_calls": [
                {"index": 0, "id": "call", "function": {"name": "read_file", "arguments": "{}"}}
            ],
        },
    ],
)
async def test_invalid_metadata_or_ambiguous_calls_fail_before_tools(delta):
    config = replace(resolve_model("gemini/test"), key_required=False)
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=metadata_stream([delta])))
    ) as client:
        with pytest.raises(ModelError):
            async for event in OpenAICompatibleAdapter(config, client).stream("s", [], []):
                events.append(event)
    assert not any(e.type in {"tool_call", "provider_state"} for e in events)


def sse(*deltas, finish="tool_calls"):
    chunks = [{"choices": [{"delta": delta}]} for delta in deltas]
    chunks.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"


def requested(identifier):
    function = {"name": "read_file", "arguments": '{"path":"a"}'}
    return {"tool_calls": [{"index": 0, "id": identifier, "function": function}]}


async def answer(config, body):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    async with httpx.AsyncClient(transport=transport) as client:
        events = [e async for e in OpenAICompatibleAdapter(config, client).stream("s", [], [])]
    text = "".join(e.data["text"] for e in events if e.type == "text_delta")
    call = ToolCall(**next(e.data for e in events if e.type == "tool_call"))
    state = ProviderState(**next(e.data for e in events if e.type == "provider_state"))
    messages = [
        Message("assistant", [*([Text(text)] if text else []), call, state]),
        Message("user", [ToolResult(call.id, "file content")]),
    ]
    # As it is after a restart, which also checks the shape of the private part.
    return messages_from_data(messages_to_data(messages, provider_state=True)), text


async def test_mistral_thinking_chunks_are_read_and_sent_back_in_their_own_shape():
    config = replace(resolve_model("mistral/explicit-test"), key_required=False)
    thinking = {"type": "thinking", "thinking": [{"type": "text", "text": "Hmm."}]}
    messages, text = await answer(
        config,
        sse(
            {"content": [thinking]},
            {"content": [{"type": "text", "text": "Look"}]},
            {"content": "ing."},
            requested("abcDEF123"),
        ),
    )
    assert text == "Looking."
    sent = serialize_messages("s", messages, config=config)[1]
    assert sent["content"] == [thinking, {"type": "text", "text": "Looking."}]
    assert "reasoning_content" not in sent and sent["tool_calls"][0]["id"] == "abcDEF123"


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
async def test_reasoning_goes_back_in_the_field_it_came_in(field):
    config = replace(resolve_model("groq/explicit-test"), key_required=False)
    messages, _ = await answer(config, sse({field: "Hmm."}, requested("call_1")))
    sent = serialize_messages("s", messages, config=config)[1]
    assert sent[field] == "Hmm."
    assert len({"reasoning", "reasoning_content"} & sent.keys()) == 1


def history(identifier="call_abc123456789"):
    return [
        Message("assistant", [ToolCall(identifier, "read_file", '{"path":"a"}')]),
        Message("user", [ToolResult(identifier, "file content")]),
    ]


def test_tool_calls_of_another_model_get_ids_that_mistral_accepts():
    config = resolve_model("mistral/explicit-test")
    _, asked, told = serialize_messages("s", history(), config=config)
    made = asked["tool_calls"][0]["id"]
    assert made == told["tool_call_id"] and len(made) == 9 and made.isalnum()
    _, asked, told = serialize_messages("s", history("abcDEF123"), config=config)
    assert asked["tool_calls"][0]["id"] == told["tool_call_id"] == "abcDEF123"
    _, asked, _ = serialize_messages("s", history(), config=resolve_model("groq/test"))
    assert asked["tool_calls"][0]["id"] == "call_abc123456789"


@pytest.mark.parametrize("provider,filled", [("moonshot", 1), ("deepseek", 1), ("groq", 0)])
def test_tool_calls_of_another_model_say_something_about_reasoning(provider, filled):
    sent = serialize_messages("s", history(), config=resolve_model(provider + "/test"))
    assert [bool(item.get("reasoning_content")) for item in sent] == [False, bool(filled), False]
