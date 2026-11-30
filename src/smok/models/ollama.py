"""Ollama's native streaming API, with an explicit per-request context size."""

import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import asdict
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx

from smok.images import Image
from smok.models.base import ModelError
from smok.types import Event, Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec

MAX_EVENT_BYTES = 1_048_576
MAX_RESPONSE_BYTES = 8_388_608


def chat_url(base_url):
    parsed = urlsplit(base_url)
    prefix = parsed.path.rstrip("/").removesuffix("/v1")
    return urlunsplit((parsed.scheme, parsed.netloc, prefix + "/api/chat", parsed.query, ""))


def serialize_messages(system, messages, *, config):
    result = [{"role": "system", "content": system}]
    names = {}
    endpoint = hashlib.sha256(config.base_url.encode()).hexdigest()
    for message in messages:
        text = "\n".join(block.text for block in message.content if isinstance(block, Text))
        calls = [block for block in message.content if isinstance(block, ToolCall)]
        if message.role == "assistant":
            text = "".join(block.text for block in message.content if isinstance(block, Text))
            item = {"role": "assistant", "content": text}
            state = next(
                (block for block in message.content if isinstance(block, ProviderState)), None
            )
            if (
                state
                and state.provider == "openai_compat"
                and state.model == config.name
                and state.endpoint == endpoint
            ):
                if state.public_blocks() != (
                    "".join(block.text for block in message.content if isinstance(block, Text)),
                    calls,
                ):
                    raise ModelError("Stored provider continuation differs from the conversation.")
                thinking = state.items[0].get("reasoning_content")
                if thinking:
                    item["thinking"] = thinking
            if calls:
                functions = []
                for index, call in enumerate(calls):
                    try:
                        arguments = json.loads(call.arguments)
                    except (ValueError, TypeError, RecursionError) as exc:
                        raise ModelError(
                            "Earlier tool arguments cannot be represented for Ollama."
                        ) from exc
                    if not isinstance(arguments, dict):
                        raise ModelError("Earlier tool arguments cannot be represented for Ollama.")
                    names[call.id] = call.name
                    functions.append(
                        {
                            "type": "function",
                            "function": {"index": index, "name": call.name, "arguments": arguments},
                        }
                    )
                item["tool_calls"] = functions
            result.append(item)
        else:
            for block in message.content:
                if isinstance(block, ToolResult):
                    name = names.get(block.tool_call_id)
                    if not name:
                        raise ModelError(
                            "A tool result is missing its earlier call in this conversation."
                        )
                    result.append({"role": "tool", "tool_name": name, "content": block.content})
            images = [block.data for block in message.content if isinstance(block, Image)]
            if text or images:
                item = {"role": "user", "content": text}
                if images:
                    item["images"] = images
                result.append(item)
    return result


async def stream_objects(url, headers, payload, *, timeout, client=None):  # noqa: ASYNC109
    """Read bounded NDJSON; cancellation closes the response without retries."""
    owned = client is None
    client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False, trust_env=False
    )
    try:
        async with client.stream("POST", url, headers=headers, json=payload) as response:
            if response.status_code != 200:
                # The response body can echo prompts; only request facts are reported.
                model = str(payload.get("model", ""))[:120]
                if response.status_code == 404 and model:
                    raise ModelError(
                        f"Provider returned HTTP 404: Ollama has no installed model named "
                        f"{model!r}. Install it with `ollama pull {model}`, or choose an "
                        "installed model (`ollama list`) with --model or the model picker."
                    )
                if response.status_code == 400 and payload.get("tools"):
                    raise ModelError(
                        "Provider returned HTTP 400. This model may not support tool calling, "
                        "which Smok requires; choose a tool-capable model."
                    )
                raise ModelError(
                    f"Provider returned HTTP {response.status_code}. Check model and key."
                )
            pending, total = bytearray(), 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise ModelError(
                        "Ollama response exceeded its size limit; no tools were executed."
                    )
                pending.extend(chunk)
                while b"\n" in pending:
                    end = pending.index(b"\n")
                    if end > MAX_EVENT_BYTES:
                        raise ModelError("Ollama sent an oversized streaming event.")
                    raw = bytes(pending[:end]).strip()
                    del pending[: end + 1]
                    if raw:
                        yield _decode(raw)
                if len(pending) > MAX_EVENT_BYTES:
                    raise ModelError("Ollama sent an oversized streaming event.")
            if pending.strip():
                yield _decode(bytes(pending))
    except httpx.TimeoutException as exc:
        raise ModelError(
            "Provider timed out. Check the server or increase timeout_seconds."
        ) from exc
    except httpx.HTTPError as exc:
        raise ModelError("Cannot reach the model endpoint. Check the server and base URL.") from exc
    finally:
        if owned:
            await client.aclose()


def _decode(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ModelError("Ollama sent invalid JSON; no tools were executed.") from exc
    if not isinstance(value, dict):
        raise ModelError("Ollama stream events must be JSON objects; no tools were executed.")
    return value


def _counter(value):
    if type(value) is not int or not 0 <= value <= 2**53:
        raise ModelError("Ollama returned invalid usage counters; no tools were executed.")
    return value


class OllamaAdapter:
    def __init__(self, config, client: httpx.AsyncClient | None = None):
        self.config, self.client, self.name = config, client, config.name

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[Event]:
        key = self.config.api_key()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        options = {
            "num_ctx": self.config.context_window,
            "num_predict": self.config.max_output_tokens,
        }
        for name in ("temperature", "top_p"):
            value = getattr(self.config, name)
            if value is not None:
                options[name] = value
        payload = {
            "model": self.config.model,
            "messages": serialize_messages(system, messages, config=self.config),
            "stream": True,
            "options": options,
        }
        effort = self.config.reasoning_effort
        if effort in {"none", "low", "medium", "high"}:
            payload["think"] = False if effort == "none" else effort
        elif effort is not None:
            raise ModelError("This reasoning effort is not supported by the Ollama native adapter.")
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
                for spec in tools
            ]
        calls, text, thinking = {}, "", ""
        done, reason, usage = False, "", None
        try:
            async with aclosing(
                stream_objects(
                    chat_url(self.config.base_url),
                    headers,
                    payload,
                    timeout=self.config.timeout_seconds,
                    client=self.client,
                )
            ) as chunks:
                async for chunk in chunks:
                    if "error" in chunk:
                        raise ModelError(
                            "Ollama reported an error during streaming; no tools were executed."
                        )
                    if done:
                        raise ModelError(
                            "Ollama sent data after completion; no tools were executed."
                        )
                    message = chunk.get("message", {})
                    if (
                        not isinstance(message, dict)
                        or message.get("role", "assistant") != "assistant"
                    ):
                        raise TypeError
                    for name in ("content", "thinking"):
                        if name in message and not isinstance(message[name], str):
                            raise TypeError
                    content = message.get("content", "")
                    text += content
                    thinking += message.get("thinking", "")
                    if len(thinking.encode()) > MAX_EVENT_BYTES:
                        raise ModelError("Provider continuation exceeds its limit.")
                    if thinking_part := message.get("thinking", ""):
                        yield Event("reasoning_delta", {"text": thinking_part, "kind": "reasoning"})
                    if content:
                        yield Event("text_delta", {"text": content})
                    pending_calls = message.get("tool_calls", [])
                    if not isinstance(pending_calls, list) or len(pending_calls) > 256:
                        raise TypeError
                    for call in pending_calls:
                        if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                            raise TypeError
                        function = call["function"]
                        index = function.get("index", max(calls, default=-1) + 1)
                        if type(index) is not int or not 0 <= index < 256 or index in calls:
                            raise TypeError
                        name, arguments = function.get("name"), function.get("arguments")
                        if (
                            not isinstance(name, str)
                            or not name
                            or len(name) > 512
                            or not isinstance(arguments, dict)
                        ):
                            raise TypeError
                        calls[index] = {
                            "id": f"call_{uuid4().hex}",
                            "name": name,
                            "arguments": json.dumps(arguments, ensure_ascii=False, allow_nan=False),
                        }
                    marker = chunk.get("done", False)
                    if not isinstance(marker, bool):
                        raise TypeError
                    if marker:
                        done = True
                        reason = chunk.get("done_reason") or "stop"
                        if not isinstance(reason, str) or reason not in {"stop", "length", "load"}:
                            raise TypeError
                        if "prompt_eval_count" in chunk or "eval_count" in chunk:
                            usage = {
                                "input_tokens": _counter(chunk.get("prompt_eval_count")),
                                "output_tokens": _counter(chunk.get("eval_count")),
                                "cache_read_input_tokens": _counter(
                                    chunk.get("prompt_eval_cached_count", 0)
                                ),
                                "source": "provider",
                            }
                            if usage["cache_read_input_tokens"] > usage["input_tokens"]:
                                raise TypeError
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError) as exc:
            raise ModelError(
                "Ollama sent an unexpected event shape; no tools were executed."
            ) from exc
        if not done:
            raise ModelError("Provider stream ended early; no tools were executed.")
        if usage is not None:
            yield Event("usage", usage)
        completed = [calls[index] for index in sorted(calls)]
        if thinking and (text or completed) and reason == "stop":
            try:
                # Reuse the canonical compatible continuation grammar; the real
                # endpoint/model identity prevents another route receiving it.
                state = ProviderState(
                    "openai_compat",
                    self.config.name,
                    hashlib.sha256(self.config.base_url.encode()).hexdigest(),
                    [
                        {
                            "type": "assistant",
                            "text": text,
                            "reasoning_content": thinking,
                            "calls": completed,
                        }
                    ],
                )
            except ValueError as exc:
                raise ModelError("Invalid provider continuation; no tools were executed.") from exc
            value = asdict(state)
            value.pop("type")
            yield Event("provider_state", value)
        if reason == "stop":
            for call in completed:
                yield Event("tool_call", call)
        yield Event("stop", {"reason": "tool_calls" if completed and reason == "stop" else reason})
