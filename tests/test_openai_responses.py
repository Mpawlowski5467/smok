import copy
import json
from dataclasses import asdict, replace

import httpx
import pytest

from smok.context import Context, groups, message_tokens
from smok.gui.history import journal_view, share_projection
from smok.journal import Journal
from smok.loop import Agent
from smok.models.anthropic import serialize_messages as anthropic_messages
from smok.models.base import ModelError
from smok.models.openai_compat import serialize_messages as compatible_messages
from smok.models.openai_responses import OpenAIResponsesAdapter, continuation, serialize_messages
from smok.models.profiles import resolve_model
from smok.tools.files import Workspace
from smok.tools.registry import SPECS, ToolRegistry
from smok.types import (
    Message,
    ProviderState,
    Text,
    ToolResult,
    messages_from_data,
    messages_to_data,
)


def config(**kwargs):
    return replace(
        resolve_model("openai/explicit-test-model"), key_required=False, repo_map_tokens=0, **kwargs
    )


def output(*, tool=True):
    items = [
        {
            "id": "rs_1",
            "type": "reasoning",
            "summary": [],
            "encrypted_content": "opaque-private-reasoning",
        },
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Inspecting.", "annotations": []}],
        },
    ]
    if tool:
        items.append(
            {
                "id": "fc_1",
                "type": "function_call",
                "call_id": "call_1",
                "name": "read_file",
                "arguments": '{"path":"a.txt"}',
                "status": "completed",
            }
        )
    return items


def sse(items, *, status="completed", reason=None, delta=True):
    events = []
    if delta:
        events += [{"type": "response.output_text.delta", "delta": "Inspecting."}]
    events += [
        {
            "type": "response.output_item.added",
            "output_index": 2,
            "item": {
                "type": "function_call",
                "id": "fc_1",
                "name": "write_file",
                "arguments": "partial",
            },
        }
    ]
    response = {
        "status": status,
        "output": items,
        "usage": {
            "input_tokens": 30,
            "output_tokens": 9,
            "input_tokens_details": {"cached_tokens": 5},
        },
    }
    if reason:
        response["incomplete_details"] = {"reason": reason}
    events += [{"type": "response." + status, "response": response}]
    return "".join("data: " + json.dumps(e) + "\n\n" for e in events)


async def test_native_stream_payload_terminal_calls_usage_and_private_state(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-only")
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, text=sse(output()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = OpenAIResponsesAdapter(config(reasoning_effort="high"), client)
        events = [
            e
            async for e in adapter.stream(
                "instructions", [Message("user", [Text("inspect")])], SPECS
            )
        ]
    assert requests[0].url.path == "/v1/responses"
    assert requests[0].headers["authorization"] == "Bearer test-key-only"
    payload = json.loads(requests[0].content)
    assert payload["store"] is False and payload["include"] == ["reasoning.encrypted_content"]
    assert payload["reasoning"] == {"effort": "high", "summary": "auto"}
    assert payload["max_output_tokens"] == 4096
    assert payload["instructions"] == "instructions" and payload["input"][0]["role"] == "user"
    assert all(t["strict"] is False and "function" not in t for t in payload["tools"])
    calls = [e.data for e in events if e.type == "tool_call"]
    assert calls == [{"id": "call_1", "name": "read_file", "arguments": '{"path":"a.txt"}'}]
    assert next(e for e in events if e.type == "usage").data["cache_read_input_tokens"] == 5
    assert events[-1].data == {"reason": "tool_calls"}


@pytest.mark.parametrize(
    "name,asks",
    [
        ("gpt-4o", False),
        ("gpt-4.1-mini", False),
        ("ft:gpt-4o-mini:acme::1", False),
        ("chatgpt-4o-latest", False),
        ("gpt-5-chat-latest", False),
        ("gpt-5.2-chat-latest", False),
        ("gpt-5", True),
        ("gpt-5.2-codex", True),
        ("o4-mini", True),
        ("gpt-6", True),
    ],
)
async def test_only_reasoning_models_are_asked_for_encrypted_reasoning(name, asks):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, text=sse(output()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        adapter = OpenAIResponsesAdapter(replace(config(), model=name), client)
        assert [e async for e in adapter.stream("s", [Message("user", [Text("Hi")])], [])]
    assert ("include" in requests[0]) is asks


@pytest.mark.parametrize(
    "status,reason",
    [("incomplete", "max_output_tokens"), ("incomplete", "content_filter"), ("failed", None)],
)
async def test_partial_or_failed_response_never_yields_tool_or_continuation(status, reason):
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=sse(output(), status=status, reason=reason))
        )
    ) as client:
        try:
            async for event in OpenAIResponsesAdapter(config(), client).stream("s", [], []):
                events.append(event)
        except ModelError:
            assert status == "failed"
    assert not any(e.type in {"tool_call", "provider_state"} for e in events)
    if status == "incomplete":
        assert events[-1].data["reason"] == (
            "length" if reason == "max_output_tokens" else "incomplete"
        )


@pytest.mark.parametrize(
    "change",
    [
        "truncated",
        "duplicate",
        "bad_shape",
        "missing_cipher",
        "mismatched_text",
        "unsupported_tool",
    ],
)
async def test_invalid_stream_fails_before_any_tool(change):
    items = output()
    if change == "duplicate":
        items.append(copy.deepcopy(items[-1]))
    elif change == "bad_shape":
        items[-1]["arguments"] = {"path": "a.txt"}
    elif change == "missing_cipher":
        items[0].pop("encrypted_content")
    elif change == "mismatched_text":
        items[1]["content"][0]["text"] = "Something else"
    elif change == "unsupported_tool":
        items.append({"type": "computer_call", "id": "computer_1"})
    raw = sse(items)
    if change == "truncated":
        raw = raw[: raw.rfind("data:")]
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=raw))
    ) as client:
        with pytest.raises(ModelError):
            async for event in OpenAIResponsesAdapter(config(), client).stream("s", [], []):
                events.append(event)
    assert not any(e.type in {"tool_call", "provider_state"} for e in events)


def history():
    state = continuation(config(), output())
    text, calls = state.public_blocks()
    return [
        Message("user", [Text("inspect")]),
        Message("assistant", [Text(text), *calls, state]),
        Message("user", [ToolResult("call_1", "file content")]),
    ]


def test_private_state_round_trip_continuation_switching_and_context_estimate():
    messages = history()
    saved = messages_to_data(messages, provider_state=True)
    restored = messages_from_data(saved)
    assert restored == messages
    request = serialize_messages(config(), restored)
    assert request[1:4] == continuation(config(), output()).items
    assert request[4] == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": "file content",
    }
    for public in [
        messages_to_data(messages),
        messages_to_data(messages, images=False),
        compatible_messages("s", messages),
        anthropic_messages(messages),
        serialize_messages(config(base_url="https://different.invalid/v1"), messages),
        serialize_messages(
            config(name="openai/different-model", model="different-model"), messages
        ),
    ]:
        assert "opaque-private-reasoning" not in json.dumps(public)
        assert "file content" in json.dumps(public)
    plain = messages_from_data(messages_to_data(messages))
    assert message_tokens(messages) > message_tokens(plain)
    assert len(groups(messages)) == 2  # user request, then complete tool exchange
    saved[1]["content"][0]["text"] = "tampered public text"
    with pytest.raises(ValueError, match="does not match"):
        messages_from_data(saved)


def test_private_state_validation_rejects_unbounded_or_cross_role_payload():
    state = continuation(config(), output())
    with pytest.raises(ValueError):
        replace(state, endpoint="https://endpoint.invalid/?secret")
    with pytest.raises(ValueError):
        replace(
            state,
            items=[
                {
                    "type": "reasoning",
                    "id": "rs",
                    "summary": [],
                    "encrypted_content": "x" * 1_048_577,
                }
            ],
        )
    with pytest.raises(ValueError):
        replace(state, provider="other")
    with pytest.raises(ValueError):
        messages_from_data([{"role": "user", "content": [asdict(state)]}])
    malformed = output(tool=False)
    malformed[1]["phase"] = []
    with pytest.raises(ValueError):
        continuation(config(), malformed)


def test_assistant_phase_and_output_status_survive_native_replay():
    items = output(tool=False)
    items[1]["phase"] = "commentary"
    state = continuation(config(), items)
    assert state.items[1]["phase"] == "commentary"
    assert state.items[1]["status"] == "completed"
    messages = [Message("assistant", [Text("Inspecting."), state])]
    restored = messages_from_data(messages_to_data(messages, provider_state=True))
    assert serialize_messages(config(), restored)[1]["phase"] == "commentary"
    foreign = serialize_messages(config(base_url="https://different.invalid/v1"), restored)
    assert foreign == [{"role": "assistant", "content": "Inspecting."}]


async def test_compaction_excludes_private_reasoning_and_counts_actual_stored_bytes(tmp_path):
    summary = {
        "goal": "Inspect",
        "files_touched": [],
        "decisions": [],
        "open_todos": [],
        "notes": [],
    }
    items = output(tool=False)
    items[1]["content"][0]["text"] = json.dumps(summary)
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, text=sse(items, delta=False))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        agent = Agent(
            OpenAIResponsesAdapter(config(keep_recent=1), client),
            ToolRegistry(Workspace(tmp_path)),
            self_check=False,
        )
        agent.messages = history()
        agent.messages[0] = Message("user", [Text("older detail " * 1000)])
        agent.messages.append(Message("user", [Text("latest request")]))
        before = message_tokens(agent.messages, agent.config.chars_per_token)
        events = [e async for e in agent.compact()]
        assert "opaque-private-reasoning" not in json.dumps(requests)
        assert "provider_state" not in json.dumps([e.to_dict() for e in events])
        finished = next(e for e in events if e.type == "compaction_finished")
        assert finished.data["before_estimated_tokens"] == before
        assert finished.data["after_estimated_tokens"] == message_tokens(
            agent.messages, agent.config.chars_per_token
        )
        assert not any(isinstance(b, ProviderState) for m in agent.messages for b in m.content)


async def test_agent_resume_keeps_opaque_continuation_out_of_public_views_and_handoff(tmp_path):
    (tmp_path / "a.txt").write_text("fixture content")
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, text=sse(output(tool=len(requests) == 1)))

    journal = Journal(tmp_path)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        agent = Agent(
            OpenAIResponsesAdapter(config(), client),
            ToolRegistry(Workspace(tmp_path)),
            journal=journal,
            self_check=False,
        )
        events = [e async for e in agent.run("Inspect the file")]
        assert len(requests) == 2 and requests[1]["input"][1]["type"] == "reasoning"
        assert "provider_state" not in json.dumps([e.to_dict() for e in events])
        assert "opaque-private-reasoning" not in json.dumps(agent.state())
        assert "opaque-private-reasoning" in json.dumps(agent.state(private=True))
        report = agent.context_report()
        assert report["breakdown_estimated_tokens"]["history"] > 0
        agent.save()
    journal.close()
    view = journal_view(tmp_path, journal.id)
    assert "opaque-private-reasoning" not in json.dumps(view)
    assert "opaque-private-reasoning" not in json.dumps(
        share_projection(journal_view(tmp_path, journal.id, private=True), include_tools=True)
    )
    resumed = Journal(tmp_path, resume=journal.id)
    try:
        agent = Agent(
            OpenAIResponsesAdapter(config()),
            ToolRegistry(Workspace(tmp_path)),
            journal=resumed,
            self_check=False,
        )
        agent.restore(resumed.loaded)
        assert any(isinstance(b, ProviderState) for m in agent.messages for b in m.content)
        assert "opaque-private-reasoning" in json.dumps(
            serialize_messages(config(), agent.messages)
        )
        prefix, tail = Context.partition([*agent.messages, Message("user", [Text("new")])], 1)
        assert any(isinstance(b, ProviderState) for m in prefix for b in m.content)
        assert "opaque-private-reasoning" not in json.dumps(messages_to_data(prefix, images=False))
        assert "opaque-private-reasoning" not in json.dumps(messages_to_data(tail))

    finally:
        resumed.close()
