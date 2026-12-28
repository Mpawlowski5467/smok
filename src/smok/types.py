"""Provider-neutral conversation blocks and serializable core events."""

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from smok.images import Image


@dataclass(frozen=True)
class Text:
    text: str
    type: Literal["text"] = "text"


class RuntimeHint(Text):
    """Transient request text; cache boundaries must precede this changing note."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # Keep raw JSON so malformed calls can receive a useful tool error.
    type: Literal["tool_call"] = "tool_call"


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False
    type: Literal["tool_result"] = "tool_result"


@dataclass(frozen=True)
class ProviderState:
    """Private continuation material, never a UI event or a text handoff.

    Endpoint is a SHA256 identity, not a URL that could contain credentials.
    The bounded canonical item grammar prevents arbitrary persisted payloads.
    """

    provider: str
    model: str
    endpoint: str
    items: list[dict]
    type: Literal["provider_state"] = "provider_state"

    def __post_init__(self):
        if (
            not isinstance(self.provider, str)
            or self.provider not in {"openai_responses", "openai_compat"}
            or not isinstance(self.model, str)
            or not 1 <= len(self.model) <= 1024
            or not isinstance(self.endpoint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", self.endpoint)
            or not isinstance(self.items, list)
            or len(self.items) > 256
        ):
            raise ValueError("Invalid provider continuation state.")
        try:
            if len(json.dumps(self.items, allow_nan=False).encode()) > 1_048_576:
                raise ValueError("Provider continuation state exceeds its limit.")
        except (TypeError, RecursionError) as exc:
            raise ValueError("Invalid provider continuation state.") from exc
        if self.provider == "openai_compat":
            self._validate_compatible()
            return
        identifiers, calls = set(), set()
        for item in self.items:
            if not isinstance(item, dict):
                raise ValueError("Invalid provider continuation item.")
            kind = item.get("type")
            if "status" in item and item["status"] != "completed":
                raise ValueError("Incomplete provider continuation item.")
            if "id" in item:
                identifier = item["id"]
                if not isinstance(identifier, str) or not identifier or identifier in identifiers:
                    raise ValueError("Invalid provider item identity.")
                identifiers.add(identifier)
            if kind == "function_call":
                required = {"type", "call_id", "name", "arguments"}
                if (
                    not required <= item.keys() <= required | {"id", "status"}
                    or not all(isinstance(item[k], str) for k in ("call_id", "name", "arguments"))
                    or not item["call_id"]
                    or not item["name"]
                    or item["call_id"] in calls
                ):
                    raise ValueError("Invalid provider function call.")
                calls.add(item["call_id"])
            elif kind == "reasoning":
                if (
                    not {"type", "id", "summary", "encrypted_content"}
                    <= item.keys()
                    <= {"type", "id", "summary", "encrypted_content", "status"}
                    or not isinstance(item["summary"], list)
                    or len(item["summary"]) > 256
                    or not all(
                        isinstance(p, dict)
                        and set(p) == {"type", "text"}
                        and p["type"] == "summary_text"
                        and isinstance(p["text"], str)
                        for p in item["summary"]
                    )
                    or not isinstance(item["encrypted_content"], str)
                    or not item["encrypted_content"]
                ):
                    raise ValueError("Invalid encrypted reasoning continuation.")
            elif kind == "message":
                required = {"type", "id", "role", "status", "content"}
                if (
                    not required <= item.keys() <= required | {"phase"}
                    or item["role"] != "assistant"
                    or (
                        item.get("phase") is not None
                        and (
                            not isinstance(item["phase"], str)
                            or item["phase"] not in {"commentary", "partial_answer", "final_answer"}
                        )
                    )
                    or not isinstance(item["content"], list)
                    or len(item["content"]) > 256
                ):
                    raise ValueError("Invalid provider message.")
                for part in item["content"]:
                    if not isinstance(part, dict) or not (
                        (
                            set(part) == {"type", "text", "annotations"}
                            and part["type"] == "output_text"
                            and isinstance(part["text"], str)
                            and part["annotations"] == []
                        )
                        or (
                            set(part) == {"type", "refusal"}
                            and part["type"] == "refusal"
                            and isinstance(part["refusal"], str)
                        )
                    ):
                        raise ValueError("Invalid provider message content.")
            else:
                raise ValueError("Unsupported provider continuation item.")

    def public_blocks(self):
        if self.provider == "openai_compat":
            item = self.items[0]
            return item["text"], [ToolCall(**call) for call in item["calls"]]
        text, calls = "", []
        for item in self.items:
            if item["type"] == "message":
                text += "".join(p.get("text", p.get("refusal", "")) for p in item["content"])
            elif item["type"] == "function_call":
                calls.append(ToolCall(item["call_id"], item["name"], item["arguments"]))
        return text, calls

    def _validate_compatible(self):
        if len(self.items) != 1 or not isinstance(self.items[0], dict):
            raise ValueError("Invalid compatible continuation state.")
        item = self.items[0]
        required = {"type", "text", "reasoning_content", "calls"}
        if (
            not required
            <= item.keys()
            <= required | {"reasoning_details", "reasoning_field", "extra_content", "tool_extra"}
            or item["type"] != "assistant"
            or item.get("reasoning_field", "reasoning") not in ("reasoning", "content")
            or not isinstance(item["text"], str)
            or not isinstance(item["reasoning_content"], str)
            or not isinstance(item["calls"], list)
            or len(item["calls"]) > 256
        ):
            raise ValueError("Invalid compatible continuation state.")
        ids = set()
        for call in item["calls"]:
            if (
                not isinstance(call, dict)
                or set(call) != {"id", "name", "arguments"}
                or not all(isinstance(call[k], str) for k in call)
                or not call["id"]
                or not call["name"]
                or call["id"] in ids
            ):
                raise ValueError("Invalid compatible continuation call.")
            ids.add(call["id"])
        if "reasoning_details" in item:
            details = item["reasoning_details"]
            if not isinstance(details, list) or len(details) > 4096:
                raise ValueError("Invalid reasoning details.")
            for detail in details:
                if (
                    not isinstance(detail, dict)
                    or set(detail)
                    - {"type", "id", "format", "index", "text", "summary", "data", "signature"}
                    or not isinstance(detail.get("type"), str)
                    or detail["type"]
                    not in {"reasoning.text", "reasoning.summary", "reasoning.encrypted"}
                    or any(
                        v is not None and not isinstance(v, str)
                        for k, v in detail.items()
                        if k != "index"
                    )
                    or (
                        "index" in detail
                        and (
                            not isinstance(detail["index"], int)
                            or isinstance(detail["index"], bool)
                            or detail["index"] < 0
                        )
                    )
                ):
                    raise ValueError("Invalid reasoning details.")
        if "extra_content" in item:
            validate_google_state(item["extra_content"])
        if "tool_extra" in item:
            extra = item["tool_extra"]
            if not isinstance(extra, dict) or not extra.keys() <= ids:
                raise ValueError("Private tool metadata has no matching tool call.")
            for value in extra.values():
                validate_google_state(value)


def validate_google_state(value):
    if (
        not isinstance(value, dict)
        or set(value) != {"google"}
        or not isinstance(value["google"], dict)
        or set(value["google"]) != {"thought_signature"}
        or not isinstance(value["google"]["thought_signature"], str)
        or not value["google"]["thought_signature"]
    ):
        raise ValueError("Invalid private thought signature.")


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: list[Text | Image | ToolCall | ToolResult | ProviderState]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    requires_approval: bool = False


@dataclass(frozen=True)
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def messages_to_data(messages: list[Message], *, images=True, provider_state=False) -> list[dict]:
    result = [
        {
            "role": message.role,
            "content": [
                asdict(block)
                for block in message.content
                if provider_state or not isinstance(block, ProviderState)
            ],
        }
        for message in messages
    ]
    if not images:
        for message in result:
            message["content"] = [
                {
                    "type": "text",
                    "text": "[User image omitted from text handoff; ask for it again if needed.]",
                }
                if block["type"] == "image"
                else block
                for block in message["content"]
            ]
    return result


def messages_from_data(data) -> list[Message]:
    if not isinstance(data, list) or len(data) > 10000:
        raise ValueError("Invalid session message list.")
    messages = []
    pending = set()
    for item in data:
        if not isinstance(item, dict) or set(item) != {"role", "content"}:
            raise ValueError("Invalid session message.")
        role, blocks = item["role"], item["content"]
        if (
            not isinstance(role, str)
            or role not in {"user", "assistant"}
            or not isinstance(blocks, list)
            or not blocks
        ):
            raise ValueError("Invalid session role or content.")
        parsed = []
        if not all(isinstance(b, dict) for b in blocks):
            raise ValueError("Invalid session block.")
        if pending and (role != "user" or any(b.get("type") != "tool_result" for b in blocks)):
            raise ValueError("Session contains unmatched tool calls.")
        for block in blocks:
            if not isinstance(block, dict):
                raise ValueError("Invalid session block.")
            kind = block.get("type")
            if kind == "text" and set(block) == {"type", "text"} and isinstance(block["text"], str):
                parsed.append(Text(block["text"]))
            elif (
                kind == "image" and role == "user" and set(block) == {"type", "media_type", "data"}
            ):
                parsed.append(Image(block["media_type"], block["data"]))
            elif (
                kind == "provider_state"
                and role == "assistant"
                and set(block) == {"type", "provider", "model", "endpoint", "items"}
            ):
                parsed.append(ProviderState(**block))
            elif (
                kind == "tool_call"
                and role == "assistant"
                and set(block) == {"type", "id", "name", "arguments"}
            ):
                if (
                    not all(isinstance(block[k], str) for k in ("id", "name", "arguments"))
                    or not block["id"]
                    or block["id"] in pending
                ):
                    raise ValueError("Invalid saved tool call.")
                parsed.append(ToolCall(block["id"], block["name"], block["arguments"]))
                pending.add(block["id"])
            elif (
                kind == "tool_result"
                and role == "user"
                and set(block) == {"type", "tool_call_id", "content", "is_error"}
            ):
                if (
                    not isinstance(block["tool_call_id"], str)
                    or block["tool_call_id"] not in pending
                    or not isinstance(block["content"], str)
                    or not isinstance(block["is_error"], bool)
                ):
                    raise ValueError("Invalid saved tool result.")
                pending.remove(block["tool_call_id"])
                parsed.append(
                    ToolResult(block["tool_call_id"], block["content"], block["is_error"])
                )
            else:
                raise ValueError("Unsupported saved message block.")
        if role == "user" and pending:
            raise ValueError("Session contains an incomplete tool-result group.")
        states = [b for b in parsed if isinstance(b, ProviderState)]
        if (
            len(states) > 1
            or (states and not any(isinstance(b, (Text, ToolCall)) for b in parsed))
            or (
                states
                and states[0].public_blocks()
                != (
                    "".join(b.text for b in parsed if isinstance(b, Text)),
                    [b for b in parsed if isinstance(b, ToolCall)],
                )
            )
        ):
            raise ValueError("Provider continuation does not match public session content.")
        messages.append(Message(role, parsed))
    if pending:
        raise ValueError("Session ends with unmatched tool calls.")
    return messages
