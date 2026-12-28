import hashlib
import json
import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from smok.images import Image
from smok.models.base import ModelError
from smok.models.profiles import ModelConfig
from smok.models.sse import stream_json
from smok.types import Event, Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec


def google_state(value):
    """Extract the documented opaque signature only, not arbitrary provider data."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise TypeError("Invalid provider metadata")
    google = value.get("google")
    if google is None:
        return None
    if not isinstance(google, dict):
        raise TypeError("Invalid Google metadata")
    signature = google.get("thought_signature")
    if signature is None:
        return None
    if not isinstance(signature, str) or not signature:
        raise TypeError("Invalid Google signature")
    return {"google": {"thought_signature": signature}}


def thinking_and_text(content):
    """Mistral sends a list of chunks while a model thinks, and plain text otherwise."""
    if not isinstance(content, list):
        return "", content
    thinking, text = "", ""
    for part in content:
        if part["type"] == "thinking":
            thinking += "".join(piece.get("text", "") for piece in part["thinking"])
        elif part["type"] == "text":
            text += part["text"]
        else:
            raise TypeError("Unsupported content chunk")
    return thinking, text


def fit_provider(result, base_url):
    """Adjust history that another model may have written to what this service accepts."""
    host = urlsplit(base_url).hostname or ""
    for item in result:
        # With tools, these refuse earlier answers that say nothing about their reasoning.
        if item["role"] == "assistant" and re.search(r"(^|\.)(deepseek|moonshot)\.", host):
            item.setdefault("reasoning_content", " ")
        if re.search(r"(^|\.)mistral\.", host):
            for holder, key in [
                *((call, "id") for call in item.get("tool_calls", [])),
                *([(item, "tool_call_id")] if "tool_call_id" in item else []),
            ]:
                # Only nine letters and digits are accepted. The same ID gives the same one.
                if not re.fullmatch(r"[a-zA-Z0-9]{9}", holder[key]):
                    holder[key] = hashlib.sha256(holder[key].encode()).hexdigest()[:9]
    return result


def serialize_messages(
    system: str, messages: list[Message], *, config=None
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for message in messages:
        text = "\n".join(b.text for b in message.content if isinstance(b, Text))
        calls = [b for b in message.content if isinstance(b, ToolCall)]
        if message.role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": text or None}
            private = {}
            state = next((b for b in message.content if isinstance(b, ProviderState)), None)
            if (
                config is not None
                and state is not None
                and (
                    state.provider == "openai_compat"
                    and state.model == config.name
                    and state.endpoint == hashlib.sha256(config.base_url.encode()).hexdigest()
                )
            ):
                if state.public_blocks() != (
                    "".join(b.text for b in message.content if isinstance(b, Text)),
                    calls,
                ):
                    raise ModelError("Stored provider continuation differs from the conversation.")
                private = state.items[0]
                if private.get("reasoning_details"):
                    item["reasoning_details"] = private["reasoning_details"]
                elif private["reasoning_content"]:
                    # Sent back the way it came: services refuse a field they do not know.
                    field = private.get("reasoning_field", "reasoning_content")
                    item[field] = private["reasoning_content"]
                    if field == "content":
                        thought = {"type": "text", "text": private["reasoning_content"]}
                        item["content"] = [{"type": "thinking", "thinking": [thought]}]
                        if text:
                            item["content"].append({"type": "text", "text": text})
                if "extra_content" in private:
                    item["extra_content"] = private["extra_content"]
            if calls:
                item["tool_calls"] = [
                    {
                        "id": b.id,
                        "type": "function",
                        "function": {"name": b.name, "arguments": b.arguments},
                    }
                    for b in calls
                ]
                for call in item["tool_calls"]:
                    if extra := private.get("tool_extra", {}).get(call["id"]):
                        call["extra_content"] = extra
            result.append(item)
        else:
            for block in message.content:
                if isinstance(block, ToolResult):
                    result.append(
                        {
                            "role": "tool",
                            "tool_call_id": block.tool_call_id,
                            "content": block.content,
                        }
                    )
            if any(isinstance(b, Image) for b in message.content):
                parts = []
                for b in message.content:
                    if isinstance(b, Text):
                        parts.append({"type": "text", "text": b.text})
                    elif isinstance(b, Image):
                        parts.append(
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{b.media_type};base64,{b.data}",
                                    "detail": "auto",
                                },
                            }
                        )
                result.append({"role": "user", "content": parts})
            elif text:
                result.append({"role": "user", "content": text})
    return result if config is None else fit_provider(result, config.base_url)


class OpenAICompatibleAdapter:
    def __init__(self, config: ModelConfig, client: httpx.AsyncClient | None = None):
        self.config, self.client, self.name = config, client, config.name

    async def stream(
        self, system: str, messages: list[Message], tools: list[ToolSpec]
    ) -> AsyncIterator[Event]:
        key = self.config.api_key()
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": serialize_messages(system, messages, config=self.config),
            "stream": True,
            "stream_options": {"include_usage": True},
            self.config.token_parameter: self.config.max_output_tokens,
        }
        for name in ("reasoning_effort", "temperature", "top_p"):
            value = getattr(self.config, name)
            if value is not None:
                payload[name] = value
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        calls: dict[int, dict[str, str]] = {}
        reason, reasoning, full_text = "", "", ""
        reasoning_details, tool_extra, message_extra = [], {}, None
        reasoning_display_source, reasoning_field = None, "reasoning_content"
        metadata_bytes = 0
        done = False
        try:
            async with aclosing(
                stream_json(
                    f"{self.config.base_url}/chat/completions",
                    headers,
                    payload,
                    timeout=self.config.timeout_seconds,
                    client=self.client,
                )
            ) as chunks:
                async for chunk in chunks:
                    if chunk is None:
                        done = True
                        break
                    if "error" in chunk:
                        raise ModelError("Provider reported an error during streaming.")
                    if usage := chunk.get("usage"):
                        yield Event(
                            "usage",
                            {
                                "input_tokens": usage.get("prompt_tokens", 0),
                                "output_tokens": usage.get("completion_tokens", 0),
                                "cache_read_input_tokens": (
                                    usage.get("prompt_tokens_details") or {}
                                ).get("cached_tokens", 0),
                                "source": "provider",
                            },
                        )
                    for choice in chunk.get("choices", []):
                        if choice.get("index", 0) != 0:
                            continue
                        delta = choice.get("delta", {})
                        thinking, text = thinking_and_text(delta.get("content"))
                        parts = {
                            "reasoning_content": delta.get("reasoning_content"),
                            "reasoning": delta.get("reasoning"),
                            "content": thinking,
                        }
                        if field := next((name for name in parts if parts[name]), None):
                            reasoning_field, reasoning_part = field, parts[field]
                            if not isinstance(reasoning_part, str):
                                raise TypeError("Invalid reasoning delta")
                            reasoning += reasoning_part
                            if len(reasoning.encode()) > 1_048_576:
                                raise ModelError("Provider continuation exceeds its limit.")
                            # Plaintext reasoning is a display event, separate from
                            # both the answer and the private replay credential.
                            if reasoning_display_source in {None, "text"}:
                                reasoning_display_source = "text"
                                yield Event(
                                    "reasoning_delta",
                                    {"text": reasoning_part, "kind": "reasoning"},
                                )
                        if details := delta.get("reasoning_details"):
                            if (
                                not isinstance(details, list)
                                or len(reasoning_details) + len(details) > 4096
                            ):
                                raise TypeError("Invalid reasoning details")
                            reasoning_details.extend(details)
                            metadata_bytes += len(json.dumps(details).encode())
                            if metadata_bytes > 1_048_576:
                                raise ModelError("Provider continuation exceeds its limit.")
                            if reasoning_display_source in {None, "details"}:
                                for detail in details:
                                    if not isinstance(detail, dict):
                                        raise TypeError("Invalid reasoning detail")
                                    detail_kind = detail.get("type")
                                    field = {
                                        "reasoning.text": "text",
                                        "reasoning.summary": "summary",
                                    }.get(detail_kind)
                                    if field is None:
                                        continue
                                    display = detail.get(field)
                                    if display is not None and not isinstance(display, str):
                                        raise TypeError("Invalid reasoning text")
                                    if display:
                                        reasoning_display_source = "details"
                                        yield Event(
                                            "reasoning_delta",
                                            {
                                                "text": display,
                                                "kind": (
                                                    "summary" if field == "summary" else "reasoning"
                                                ),
                                            },
                                        )
                        if extra := google_state(delta.get("extra_content")):
                            if message_extra is not None and message_extra != extra:
                                raise TypeError("Conflicting thought signatures")
                            message_extra = extra
                            metadata_bytes += len(json.dumps(extra).encode())
                        if text:
                            full_text += text
                            yield Event("text_delta", {"text": text})
                        for part in delta.get("tool_calls", []):
                            index = part.get("index")
                            if index is None:
                                # Some Gemini compatibility streams supply a full,
                                # ID-bearing call without the Chat Completions index.
                                # Never guess how to attach anonymous fragments.
                                function = part.get("function", {})
                                if (
                                    not isinstance(part.get("id"), str)
                                    or not part["id"]
                                    or not isinstance(function.get("name"), str)
                                    or not function["name"]
                                    or not isinstance(function.get("arguments"), str)
                                    or any(c["id"] == part["id"] for c in calls.values())
                                ):
                                    raise TypeError("Ambiguous indexless tool call")
                                index = max(calls, default=-1) + 1
                            if (
                                not isinstance(index, int)
                                or isinstance(index, bool)
                                or not 0 <= index < 256
                            ):
                                raise TypeError("Invalid tool index")
                            call = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                            if part.get("id"):
                                if call["id"] and call["id"] != part["id"]:
                                    raise TypeError("Conflicting tool identity")
                                call["id"] = part["id"]
                            if extra := google_state(part.get("extra_content")):
                                if index in tool_extra and tool_extra[index] != extra:
                                    raise TypeError("Conflicting thought signatures")
                                tool_extra[index] = extra
                                metadata_bytes += len(json.dumps(extra).encode())
                            function = part.get("function", {})
                            call["name"] += function.get("name") or ""
                            arguments = function.get("arguments") or ""
                            call["arguments"] += (
                                json.dumps(arguments) if isinstance(arguments, dict) else arguments
                            )
                        if metadata_bytes > 1_048_576:
                            raise ModelError("Provider continuation exceeds its limit.")
                        reason = choice.get("finish_reason") or reason
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ModelError(
                "Provider sent an unexpected event shape; no tools were executed."
            ) from exc
        if not done or not reason:
            raise ModelError("Provider stream ended early; no tools were executed.")
        completed_calls = []
        for index in sorted(calls):
            call = calls[index]
            call["id"] = call["id"] or f"call_{uuid4().hex}"
            completed_calls.append(call)
        if (
            (reasoning or reasoning_details or tool_extra or message_extra)
            and (full_text or completed_calls)
            and reason in {"stop", "tool_calls"}
        ):
            try:
                private = {
                    "type": "assistant",
                    "text": full_text,
                    "reasoning_content": reasoning,
                    "calls": completed_calls,
                }
                if reasoning_field != "reasoning_content":
                    private["reasoning_field"] = reasoning_field
                if reasoning_details:
                    private["reasoning_details"] = reasoning_details
                if message_extra:
                    private["extra_content"] = message_extra
                if tool_extra:
                    private["tool_extra"] = {
                        calls[i]["id"]: extra for i, extra in tool_extra.items()
                    }
                state = ProviderState(
                    "openai_compat",
                    self.config.name,
                    hashlib.sha256(self.config.base_url.encode()).hexdigest(),
                    [private],
                )
            except ValueError as exc:
                raise ModelError(
                    "Provider returned invalid continuation state; no tools were executed."
                ) from exc
            data = asdict(state)
            data.pop("type")
            yield Event("provider_state", data)
        for call in completed_calls:
            yield Event("tool_call", call)
        yield Event("stop", {"reason": reason})
