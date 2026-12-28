"""Displayable thinking stays separate from answers and opaque continuation data."""

import json
from collections import deque
from dataclasses import replace

import httpx
import pytest

from smok.gui.history import append_event, journal_view, share_projection
from smok.journal import Journal
from smok.loop import Agent
from smok.models.base import ModelError
from smok.models.ollama import OllamaAdapter
from smok.models.openai_compat import OpenAICompatibleAdapter
from smok.models.openai_responses import OpenAIResponsesAdapter
from smok.models.profiles import resolve_model
from smok.tools.files import Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Event, Text, messages_to_data


def encode(events, *, done=False):
    return "".join("data: " + json.dumps(event) + "\n\n" for event in events) + (
        "data: [DONE]\n\n" if done else ""
    )


def compatible(*deltas):
    return encode(
        [{"choices": [{"delta": delta}]} for delta in deltas]
        + [{"choices": [{"delta": {"content": "Ready."}, "finish_reason": "stop"}]}],
        done=True,
    )


def config(provider="deepseek", **kwargs):
    return replace(
        resolve_model(provider + "/activity-test"),
        key_required=False,
        repo_map_tokens=0,
        **kwargs,
    )


async def collect(adapter, cfg, body):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    ) as client:
        return [event async for event in adapter(cfg, client).stream("s", [], [])]


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
async def test_compatible_plaintext_thinking_is_separate_from_answer(field):
    events = await collect(
        OpenAICompatibleAdapter,
        config(),
        compatible({field: "Checking "}, {field: "the inputs."}),
    )
    assert [e.data for e in events if e.type == "reasoning_delta"] == [
        {"text": "Checking ", "kind": "reasoning"},
        {"text": "the inputs.", "kind": "reasoning"},
    ]
    assert [e.data for e in events if e.type == "text_delta"] == [{"text": "Ready."}]


async def test_only_display_fields_leave_signed_compatible_reasoning_details():
    events = await collect(
        OpenAICompatibleAdapter,
        config("openrouter"),
        compatible(
            {
                "reasoning_details": [
                    {
                        "type": "reasoning.text",
                        "text": "Inspecting inputs.",
                        "signature": "private-signature",
                    },
                    {"type": "reasoning.encrypted", "data": "private-ciphertext"},
                    {"type": "reasoning.summary", "summary": "Found a useful check."},
                ],
                "extra_content": {"google": {"thought_signature": "private-google-signature"}},
            }
        ),
    )
    public = [event.to_dict() for event in events if event.type != "provider_state"]
    assert [e.data for e in events if e.type == "reasoning_delta"] == [
        {"text": "Inspecting inputs.", "kind": "reasoning"},
        {"text": "Found a useful check.", "kind": "summary"},
    ]
    assert "private-" not in json.dumps(public)
    assert "private-ciphertext" in json.dumps(
        next(event.data for event in events if event.type == "provider_state")
    )


async def test_compatible_duplicate_reasoning_channels_render_once():
    events = await collect(
        OpenAICompatibleAdapter,
        config(),
        compatible(
            {
                "reasoning": "One thought.",
                "reasoning_details": [{"type": "reasoning.text", "text": "One thought."}],
            }
        ),
    )
    assert [e.data["text"] for e in events if e.type == "reasoning_delta"] == ["One thought."]


def responses(summary="Inspecting inputs."):
    return {
        "type": "response.completed",
        "response": {
            "status": "completed",
            "output": [
                {
                    "id": "rs_1",
                    "type": "reasoning",
                    "summary": [{"type": "summary_text", "text": summary}],
                    "encrypted_content": "private-ciphertext",
                },
                {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": "Ready.", "annotations": []}],
                },
            ],
        },
    }


@pytest.mark.parametrize("streamed", [False, True])
async def test_responses_projects_public_summary_without_duplicate_or_ciphertext(streamed):
    chunks = []
    if streamed:
        chunks.append(
            {
                "type": "response.reasoning_summary_text.delta",
                "output_index": 0,
                "summary_index": 0,
                "delta": "Inspecting ",
                "item_id": "rs_1",
            }
        )
    # Raw reasoning content is not a display channel for Responses models.
    chunks.append({"type": "response.reasoning_text.delta", "delta": "private-raw"})
    chunks.append(responses())
    events = await collect(OpenAIResponsesAdapter, config("openai"), encode(chunks))
    display = [event.data for event in events if event.type == "reasoning_delta"]
    assert "".join(item["text"] for item in display) == "Inspecting inputs."
    assert all(item["kind"] == "summary" for item in display)
    public = [event.to_dict() for event in events if event.type != "provider_state"]
    assert "private-" not in json.dumps(public)
    assert [e.data for e in events if e.type == "text_delta"] == [{"text": "Ready."}]


async def test_invalid_summary_does_not_authorize_pending_tools():
    events = []
    body = encode(
        [
            {
                "type": "response.reasoning_summary_text.delta",
                "output_index": 0,
                "summary_index": 0,
                "delta": {"encrypted_content": "private-ciphertext"},
            },
            responses(),
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    ) as client:
        with pytest.raises(ModelError):
            async for event in OpenAIResponsesAdapter(config("openai"), client).stream("s", [], []):
                events.append(event)
    assert not events


async def test_thinking_survives_local_history_but_not_answer_handoff_or_share(tmp_path):
    journal = Journal(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=compatible({"reasoning": "Considering the input."}))
        )
    ) as client:
        agent = Agent(
            OpenAICompatibleAdapter(config(), client),
            ToolRegistry(Workspace(tmp_path)),
            journal=journal,
            self_check=False,
        )
        events = []
        async for event in agent.run("Check the input"):
            events.append(event)
            journal.write(event)
        assert any(e.type == "reasoning_delta" for e in events)
        assert all(e.type != "provider_state" for e in events)
        answer = [b.text for b in agent.messages[-1].content if isinstance(b, Text)]
        assert answer == ["Ready."]
        assert "Considering the input." not in json.dumps(messages_to_data(agent.messages))
        started = next(e.data for e in events if e.type == "turn_started")
        finished = next(e.data for e in events if e.type == "turn_finished")
        assert 0 < started["started_at"] <= finished["finished_at"]
        assert finished["seconds"] >= 0
    journal.close()
    view = journal_view(tmp_path, journal.id)
    assert any(event["type"] == "reasoning_delta" for event in view["events"])
    assert "Considering the input." not in json.dumps(share_projection(view))


def test_reasoning_history_coalesces_by_kind_and_worker_without_evicting_actions():
    events = deque(maxlen=400)
    append_event(events, Event("tool_call", {"id": "file", "name": "read_file"}))
    for _ in range(500):
        append_event(events, Event("reasoning_delta", {"text": "x", "kind": "reasoning"}))
    append_event(events, Event("reasoning_delta", {"text": "Summary", "kind": "summary"}))
    append_event(
        events, Event("reasoning_delta", {"text": "Worker", "kind": "summary", "worker": "a"})
    )
    assert len(events) == 4
    assert events[0]["type"] == "tool_call"
    assert events[1]["data"]["text"] == "x" * 500


async def test_ollama_thinking_streams_separately_without_projecting_provider_metadata():
    chunks = [
        {
            "message": {
                "thinking": "Checking ",
                "signature": "private-signature",
                "encrypted_content": "private-ciphertext",
            }
        },
        {"message": {"thinking": "the inputs.", "content": "Ready."}},
        {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5},
    ]
    body = "".join(json.dumps(chunk) + "\n" for chunk in chunks)
    events = await collect(OllamaAdapter, config("ollama"), body)
    assert [event.data for event in events if event.type == "reasoning_delta"] == [
        {"text": "Checking ", "kind": "reasoning"},
        {"text": "the inputs.", "kind": "reasoning"},
    ]
    assert [event.data for event in events if event.type == "text_delta"] == [{"text": "Ready."}]
    assert "private-" not in json.dumps([event.to_dict() for event in events])
    state = next(event.data for event in events if event.type == "provider_state")
    assert state["items"][0]["reasoning_content"] == "Checking the inputs."


@pytest.mark.parametrize("thinking", [{"text": "invalid shape"}, "x" * 1_048_577])
async def test_ollama_invalid_thinking_is_not_projected(thinking):
    body = json.dumps({"message": {"thinking": thinking}}) + "\n"
    events = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))
    ) as client:
        with pytest.raises(ModelError):
            async for event in OllamaAdapter(config("ollama"), client).stream("s", [], []):
                events.append(event)
    assert not events
