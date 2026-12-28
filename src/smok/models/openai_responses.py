"""Native, stateless Responses streaming with private reasoning continuation.

Only terminal, completed response output can authorize tool execution. Partial
argument deltas are never converted into tool calls. No provider conversation or
response is stored server-side by this adapter.
"""

import hashlib
import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import asdict
from urllib.parse import urlsplit, urlunsplit

import httpx

from smok.images import Image
from smok.models.base import ModelError
from smok.models.profiles import ModelConfig
from smok.models.sse import stream_json
from smok.types import Event, Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec

# These answer HTTP 400 when they are asked for encrypted reasoning, because they have none.
WITHOUT_REASONING = re.compile(r"(gpt-3|gpt-4|chatgpt-4|gpt-5[\d.]*-chat)")


def endpoint_identity(config):
    return hashlib.sha256(config.base_url.encode()).hexdigest()


def serialize_messages(config, messages):
    result = []

    def add_content(role, content):
        # Foreign-provider history has no Responses output IDs/status. The
        # documented easy-input assistant form accepts plain text instead.
        result.append(
            {
                "role": role,
                "content": "".join(p["text"] for p in content) if role == "assistant" else content,
            }
        )

    for message in messages:
        state = next((b for b in message.content if isinstance(b, ProviderState)), None)
        if state is not None and (
            state.provider == "openai_responses"
            and state.model == config.name
            and state.endpoint == endpoint_identity(config)
        ):
            public = (
                "".join(b.text for b in message.content if isinstance(b, Text)),
                [b for b in message.content if isinstance(b, ToolCall)],
            )
            if state.public_blocks() != public:
                raise ModelError("Stored provider continuation differs from the conversation.")
            result.extend(state.items)
            continue
        content = []
        for block in message.content:
            if isinstance(block, Text):
                content.append(
                    {
                        "type": "input_text",
                        "text": block.text,
                    }
                )
            elif isinstance(block, Image):
                content.append(
                    {
                        "type": "input_image",
                        "image_url": f"data:{block.media_type};base64,{block.data}",
                        "detail": "auto",
                    }
                )
            elif isinstance(block, ToolCall):
                if content:
                    add_content(message.role, content)
                    content = []
                result.append(
                    {
                        "type": "function_call",
                        "call_id": block.id,
                        "name": block.name,
                        "arguments": block.arguments,
                    }
                )
            elif isinstance(block, ToolResult):
                result.append(
                    {
                        "type": "function_call_output",
                        "call_id": block.tool_call_id,
                        "output": block.content,
                    }
                )
        if content:
            add_content(message.role, content)
    return result


def continuation(config, output):
    """Retain only the API's replay fields, never arbitrary output metadata."""
    if not isinstance(output, list) or len(output) > 256:
        raise ValueError("Invalid output")
    items = []
    for raw in output:
        if not isinstance(raw, dict) or raw.get("status") not in {None, "completed"}:
            raise ValueError("Incomplete output")
        kind = raw.get("type")
        item = {"type": kind}
        if "id" in raw:
            item["id"] = raw["id"]
        if "status" in raw:
            item["status"] = raw["status"]
        if kind == "reasoning":
            # Explicitly requested encrypted content is the replay credential.
            # Public summaries are projected separately; this opaque replay
            # object itself must never become a UI event or transcript block.
            item.update(
                summary=raw.get("summary", []), encrypted_content=raw.get("encrypted_content")
            )
        elif kind == "function_call":
            item.update({k: raw.get(k) for k in ("call_id", "name", "arguments")})
        elif kind == "message":
            item.update(role=raw.get("role"), status="completed", content=[])
            if "phase" in raw:
                item["phase"] = raw["phase"]
            if not isinstance(raw.get("content"), list):
                raise ValueError("Invalid message content")
            for part in raw["content"]:
                if not isinstance(part, dict):
                    raise ValueError("Invalid message content")
                if part.get("type") == "output_text":
                    item["content"].append(
                        {"type": "output_text", "text": part.get("text"), "annotations": []}
                    )
                elif part.get("type") == "refusal":
                    item["content"].append({"type": "refusal", "refusal": part.get("refusal")})
                else:
                    raise ValueError("Unsupported message content")
        items.append(item)
    return ProviderState("openai_responses", config.name, endpoint_identity(config), items)


class OpenAIResponsesAdapter:
    def __init__(self, config: ModelConfig, client: httpx.AsyncClient | None = None):
        self.config, self.client, self.name = config, client, config.name

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[Event]:
        key = self.config.api_key()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        payload = {
            "model": self.config.model,
            "instructions": system,
            "input": serialize_messages(self.config, messages),
            "stream": True,
            "store": False,
            "max_output_tokens": self.config.max_output_tokens,
        }
        if not WITHOUT_REASONING.match(self.config.model.removeprefix("ft:")):
            payload["include"] = ["reasoning.encrypted_content"]
        if self.config.reasoning_effort is not None:
            payload["reasoning"] = {"effort": self.config.reasoning_effort}
            if self.config.reasoning_effort != "none":
                payload["reasoning"]["summary"] = "auto"
        for name in ("temperature", "top_p"):
            if (value := getattr(self.config, name)) is not None:
                payload[name] = value
        if tools:
            # Existing tools have optional properties. Responses defaults toward
            # strict schemas; explicitly disable that transformation to preserve
            # their semantics and the registry's own argument validation.
            payload["tools"] = [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                    "strict": False,
                }
                for t in tools
            ]
        completed, text = None, ""
        summaries = {}
        summary_bytes = 0
        last_summary = None
        parsed = urlsplit(self.config.base_url)
        endpoint = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path.rstrip("/") + "/responses", parsed.query, "")
        )
        try:
            async with aclosing(
                stream_json(
                    endpoint,
                    headers,
                    payload,
                    timeout=self.config.timeout_seconds,
                    client=self.client,
                )
            ) as chunks:
                async for chunk in chunks:
                    if chunk is None:
                        break
                    kind = chunk.get("type")
                    if (
                        kind in {"error", "response.failed", "response.cancelled"}
                        or "error" in chunk
                    ):
                        raise ModelError(
                            "Provider reported a Responses error; no tools were executed."
                        )
                    if kind in {"response.output_text.delta", "response.refusal.delta"}:
                        delta = chunk.get("delta")
                        if not isinstance(delta, str):
                            raise ValueError("Invalid text delta")
                        text += delta
                        if len(text.encode()) > 1_048_576:
                            raise ValueError("Output too large")
                        yield Event("text_delta", {"text": delta})
                    elif kind == "response.reasoning_summary_text.delta":
                        delta = chunk.get("delta")
                        indexes = (chunk.get("output_index"), chunk.get("summary_index"))
                        if not isinstance(delta, str) or any(
                            not isinstance(index, int) or isinstance(index, bool) or index < 0
                            for index in indexes
                        ):
                            raise ValueError("Invalid reasoning summary delta")
                        summary_bytes += len(delta.encode())
                        if summary_bytes > 1_048_576 or len(summaries) > 4096:
                            raise ValueError("Reasoning summary too large")
                        summaries[indexes] = summaries.get(indexes, "") + delta
                        if delta:
                            separator = "\n\n" if last_summary not in {None, indexes} else ""
                            yield Event(
                                "reasoning_delta", {"text": separator + delta, "kind": "summary"}
                            )
                            last_summary = indexes
                    elif kind in {"response.completed", "response.incomplete"}:
                        completed = chunk["response"]
                        if not isinstance(completed, dict) or completed.get(
                            "status"
                        ) != kind.removeprefix("response."):
                            raise ValueError("Invalid terminal response")
                        break
            if completed is None:
                raise ModelError("Provider Responses stream ended early; no tools were executed.")
            if usage := completed.get("usage"):
                if not isinstance(usage, dict):
                    raise ValueError("Invalid usage")
                details = usage.get("input_tokens_details") or {}
                yield Event(
                    "usage",
                    {
                        "input_tokens": usage.get("input_tokens", 0),
                        "output_tokens": usage.get("output_tokens", 0),
                        "cache_read_input_tokens": details.get("cached_tokens", 0),
                        "source": "provider",
                    },
                )
            if completed["status"] == "incomplete":
                detail = completed.get("incomplete_details") or {}
                reason = "length" if detail.get("reason") == "max_output_tokens" else "incomplete"
                yield Event("stop", {"reason": reason})
                return
            state = continuation(self.config, completed.get("output"))
            # Some compatible Responses servers only supply summaries in the
            # terminal output. Fill missing suffixes without duplicating deltas.
            for output_index, item in enumerate(state.items):
                if item["type"] != "reasoning":
                    continue
                for summary_index, part in enumerate(item.get("summary", [])):
                    indexes = (output_index, summary_index)
                    previous = summaries.get(indexes, "")
                    final_summary = part["text"]
                    if not final_summary.startswith(previous):
                        raise ValueError("Terminal summary does not match stream")
                    suffix = final_summary[len(previous) :]
                    if suffix:
                        summary_bytes += len(suffix.encode())
                        if summary_bytes > 1_048_576:
                            raise ValueError("Reasoning summary too large")
                        separator = "\n\n" if last_summary not in {None, indexes} else ""
                        yield Event(
                            "reasoning_delta", {"text": separator + suffix, "kind": "summary"}
                        )
                        last_summary = indexes
            final_text, calls = state.public_blocks()
            if not final_text.startswith(text):
                raise ValueError("Terminal text does not match stream")
            if final_text[len(text) :]:
                yield Event("text_delta", {"text": final_text[len(text) :]})
            if final_text or calls:
                data = asdict(state)
                data.pop("type")
                yield Event("provider_state", data)
            for call in calls:
                data = asdict(call)
                data.pop("type")
                yield Event("tool_call", data)
            yield Event("stop", {"reason": "tool_calls" if calls else "stop"})
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as exc:
            raise ModelError(
                "Provider sent an invalid Responses event; no tools were executed."
            ) from exc
