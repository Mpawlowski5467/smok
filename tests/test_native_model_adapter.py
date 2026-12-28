"""Official CLI protocol fixtures: no real authentication or inference requests."""

import asyncio
import base64
import hashlib
import io
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image as PillowImage

from smok.connections import native
from smok.images import Image
from smok.models.base import ModelError
from smok.models.native_cli import NativeCLIAdapter, _envelope
from smok.models.profiles import ModelConfig
from smok.types import Message, ProviderState, Text, ToolCall, ToolResult, ToolSpec

TOOL = ToolSpec("read_file", "Read a workspace file", {"type": "object"})


def config(provider="codex", **options):
    return ModelConfig(
        name=f"native:{provider}:test-model",
        model="test-model",
        adapter="native_cli",
        base_url="",
        api_key_env="SMOK_NATIVE_ACCOUNT_KEY",
        **options,
    )


def completed(provider="codex", *, envelope=None, usage=None):
    envelope = envelope or {
        "text": "Checking the file.",
        "tool_calls": [{"name": "read_file", "arguments": '{"path":"hello.py"}'}],
    }
    usage = usage if usage is not None else {"input_tokens": 12, "output_tokens": 8}
    if provider == "codex":
        return [
            {"type": "thread.started", "thread_id": "native-temporary"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(envelope)},
            },
            {"type": "turn.completed", "usage": usage},
        ]
    return [
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "StructuredOutput", "input": envelope}]
            },
        },
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "structured_output": envelope,
            "usage": usage,
        },
    ]


class Input:
    def __init__(self):
        self.data, self.closed = b"", False

    def write(self, data):
        self.data += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True


class Fixture:
    def __init__(self, messages, *, returncode=0, wait=False):
        self.events = messages
        self.process = SimpleNamespace(stdin=Input(), returncode=returncode, wait=self.wait)
        self.closed = False
        self.started = asyncio.Event()
        self.wait_forever = wait

    async def wait(self):
        return self.process.returncode

    async def messages(self):
        self.started.set()
        for event in self.events:
            yield event
        if self.wait_forever:
            await asyncio.Event().wait()

    async def close(self):
        self.closed = True


@pytest.fixture
def transport(monkeypatch):
    state = SimpleNamespace(fixture=Fixture(completed()), calls=[], roots=[])

    async def preflight(self, root):
        state.roots.append(root)
        return ["/official/native-cli"], {"mcp_servers.extra.enabled": False}

    async def open(command, root):
        state.calls.append(
            {
                "command": command,
                "root": root,
                "instructions": (root / "smok-instructions.txt").read_text(),
                "files": {path.name: path.read_bytes() for path in root.iterdir()},
            }
        )
        return state.fixture

    monkeypatch.setattr(NativeCLIAdapter, "_preflight", preflight)
    monkeypatch.setattr("smok.models.native_cli.Lines.open", open)
    return state


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_native_request_preserves_smok_history_and_yields_normal_tools(provider, transport):
    transport.fixture = Fixture(completed(provider))
    messages = [
        Message("user", [Text("private-user-prompt")]),
        Message(
            "assistant",
            [
                Text("Previous answer"),
                ToolCall("old-call", "read_file", "{}"),
                ProviderState(
                    provider="openai_compat",
                    model="earlier-model",
                    endpoint="a" * 64,
                    items=[
                        {
                            "type": "assistant",
                            "text": "",
                            "reasoning_content": "PRIVATE-PROVIDER-STATE",
                            "calls": [],
                        }
                    ],
                ),
            ],
        ),
        Message("user", [ToolResult("old-call", "old-tool-result")]),
    ]
    adapter = NativeCLIAdapter(config(provider))
    events = [event async for event in adapter.stream("private-system-prompt", messages, [TOOL])]
    assert [event.type for event in events] == ["text_delta", "tool_call", "usage", "stop"]
    assert events[1].data["name"] == "read_file"
    assert json.loads(events[1].data["arguments"]) == {"path": "hello.py"}
    assert events[-1].data == {"reason": "tool_calls"}
    invocation = transport.calls[0]
    assert "private-system-prompt" in invocation["instructions"]
    argv = str(invocation["command"])
    assert "private-system-prompt" not in argv and "private-user-prompt" not in argv
    data = transport.fixture.process.stdin.data.decode()
    assert "PRIVATE-PROVIDER-STATE" not in data
    assert "old-tool-result" in data and "Previous answer" in data and "old-call" in data
    assert "private-user-prompt" in data
    assert transport.fixture.closed and transport.fixture.process.stdin.closed
    assert not invocation["root"].exists()
    assert not transport.roots[0].exists()
    if provider == "codex":
        assert "StructuredOutput" not in invocation["instructions"]
        for guard in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--output-schema"):
            assert guard in invocation["command"]
        assert "features.shell_tool=false" in argv and "features.unified_exec=false" in argv
        assert "forced_login_method" not in argv
        assert invocation["command"][invocation["command"].index("--sandbox") + 1] == "read-only"
    else:
        assert "ONLY permitted native tool" in invocation["instructions"]
        example = next(
            line
            for line in invocation["instructions"].splitlines()
            if line.startswith('{"text":"","tool_calls"')
        )
        call = json.loads(example.removesuffix("."))["tool_calls"][0]
        assert json.loads(call["arguments"]) == {"path": "hello.txt"}
        assert invocation["command"][invocation["command"].index("--tools") + 1] == ""
        assert "--safe-mode" in argv and "--restricted" in argv and "--strict-mcp-config" in argv


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_tools_free_compaction_returns_unwrapped_text(provider, transport):
    summary = '{"goal":"continue"}'
    transport.fixture = Fixture(completed(provider, envelope={"text": summary, "tool_calls": []}))
    events = [
        event
        async for event in NativeCLIAdapter(config(provider)).stream(
            "Summarize",
            [Message("user", [Text("history")])],
            [],
        )
    ]
    assert events[0].data == {"text": summary}
    assert events[-1].data == {"reason": "stop"}
    assert not any(event.type == "tool_call" for event in events)


@pytest.mark.parametrize(
    "envelope",
    [
        {"text": "x", "tool_calls": [{"name": "not_a_tool", "arguments": "{}"}]},
        {"text": "x", "tool_calls": [{"name": "read_file", "arguments": "[]"}]},
        {"text": "x", "tool_calls": [{"name": "read_file", "arguments": '{"x":NaN}'}]},
        {"text": "x", "tool_calls": [{"name": "read_file", "arguments": '{"x":1,"x":2}'}]},
        {"text": "x", "tool_calls": [], "unexpected": "field"},
        {"text": None, "tool_calls": []},
    ],
)
async def test_invalid_response_exposes_no_text_or_tool_calls(envelope, transport):
    transport.fixture = Fixture(completed(envelope=envelope))
    emitted = []
    with pytest.raises(ModelError, match="invalid or oversized"):
        async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL]):
            emitted.append(event)
    assert emitted == [] and transport.fixture.closed


@pytest.mark.parametrize(
    "provider,action",
    [
        (
            "codex",
            {
                "type": "item.started",
                "item": {"type": "command_execution", "command": "PRIVATE-COMMAND"},
            },
        ),
        ("codex", {"type": "item.completed", "item": {"type": "file_change"}}),
        (
            "claude-code",
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
        ),
        (
            "claude-code",
            {
                "type": "stream_event",
                "event": {"content_block": {"type": "tool_use", "name": "Read"}},
            },
        ),
    ],
)
async def test_native_actions_abort_before_smok_tool_emission(provider, action, transport):
    transport.fixture = Fixture([action, *completed(provider)])
    with pytest.raises(ModelError, match="unsupported action") as raised:
        _ = [
            event async for event in NativeCLIAdapter(config(provider)).stream("system", [], [TOOL])
        ]
    assert "PRIVATE-COMMAND" not in str(raised.value)
    assert transport.fixture.closed


@pytest.mark.parametrize("name", ["read_file", "write_file", "edit_file", "run_shell"])
@pytest.mark.parametrize("partial", [True, False])
async def test_smok_tool_names_are_rejected_as_native_actions(name, partial, transport):
    # A name in Smok's catalog does not authorize native execution. In particular,
    # do not reinterpret the malformed Sonnet/Haiku output observed in the audit.
    block = {"type": "tool_use", "id": "native-action", "name": name, "input": {}}
    action = (
        {"type": "stream_event", "event": {"content_block": block}}
        if partial
        else {"type": "assistant", "message": {"content": [block]}}
    )
    transport.fixture = Fixture([*completed("claude-code"), action])
    emitted = []
    with pytest.raises(ModelError, match="unsupported action"):
        async for event in NativeCLIAdapter(config("claude-code")).stream(
            "system", [], [ToolSpec(name, "Smok operation", {"type": "object"})]
        ):
            emitted.append(event)
    assert emitted == [] and transport.fixture.closed


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_deferred_native_edit_still_requires_smok_approval(provider, transport, tmp_path):
    from smok.loop import Agent
    from smok.tools.files import Workspace
    from smok.tools.registry import ToolRegistry

    envelope = {
        "text": "Requesting the file change.",
        "tool_calls": [{"name": "write_file", "arguments": '{"path":"new.txt","content":"hello"}'}],
    }
    transport.fixture = Fixture(completed(provider, envelope=envelope))
    requests = []

    async def deny(prepared):
        requests.append(prepared.call.name)
        return False

    tools = ToolRegistry(Workspace(tmp_path))
    tools.allowed_tools = {"write_file"}
    tools.enable_hooks = False
    try:
        agent = Agent(NativeCLIAdapter(config(provider)), tools, approver=deny, max_iterations=1)
        events = [event async for event in agent.run("Create new.txt with hello.")]
    finally:
        await tools.close()
    assert requests == ["write_file"]
    decision = next(event for event in events if event.type == "permission_resolved")
    assert decision.data["approved"] is False
    assert not (tmp_path / "new.txt").exists()
    assert any(event.type == "tool_result" and event.data["is_error"] for event in events)


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": -1, "output_tokens": 1},
        {"input_tokens": True, "output_tokens": 1},
        {"input_tokens": 1},
        {"input_tokens": 1, "output_tokens": 1, "cached_input_tokens": 2},
    ],
)
async def test_invalid_usage_prevents_all_tool_calls(usage, transport):
    transport.fixture = Fixture(completed(usage=usage))
    emitted = []
    with pytest.raises(ModelError, match="usage"):
        async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL]):
            emitted.append(event)
    assert emitted == []


async def test_anthropic_cache_usage_is_normalized(transport):
    transport.fixture = Fixture(
        completed(
            "claude-code",
            usage={
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_input_tokens": 20,
                "cache_creation_input_tokens": 30,
            },
        )
    )
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    assert next(event.data for event in events if event.type == "usage")["input_tokens"] == 60


@pytest.mark.parametrize("returncode,remove_marker", [(1, False), (0, True)])
async def test_exit_or_incomplete_stream_executes_nothing(returncode, remove_marker, transport):
    messages = completed()
    transport.fixture = Fixture(messages[:-1] if remove_marker else messages, returncode=returncode)
    with pytest.raises(ModelError, match="interrupted or incomplete"):
        _ = [event async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL])]
    assert transport.fixture.closed


async def test_timeout_cancels_and_cleans_owned_workspace(transport):
    transport.fixture = Fixture([], wait=True)
    with pytest.raises(ModelError, match="time limit"):
        _ = [
            event
            async for event in NativeCLIAdapter(config(timeout_seconds=0.01)).stream(
                "system", [], []
            )
        ]
    assert transport.fixture.closed
    assert all(not root.exists() for root in transport.roots)


async def test_cancellation_closes_native_process_before_removing_temp_workspace(transport):
    transport.fixture = Fixture([], wait=True)

    async def run():
        return [event async for event in NativeCLIAdapter(config()).stream("system", [], [])]

    task = asyncio.create_task(run())
    await transport.fixture.started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert transport.fixture.closed
    assert all(not root.exists() for root in transport.roots)


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_images_are_real_attachments_and_history_contains_only_references(
    provider, transport
):
    buffer = io.BytesIO()
    PillowImage.new("RGB", (2, 2), "red").save(buffer, format="PNG")
    image = Image("image/png", base64.b64encode(buffer.getvalue()).decode())
    transport.fixture = Fixture(completed(provider, envelope={"text": "Red", "tool_calls": []}))
    _ = [
        event
        async for event in NativeCLIAdapter(config(provider, vision=True)).stream(
            "system",
            [Message("user", [Text("Describe"), image])],
            [],
        )
    ]
    invocation = transport.calls[0]
    data = transport.fixture.process.stdin.data.decode()
    if provider == "codex":
        assert invocation["files"]["image-1.png"] == buffer.getvalue()
        assert "--image" in invocation["command"]
        assert image.data not in data
        transcript = json.loads(data)
    else:
        content = json.loads(data)["message"]["content"]
        assert content[-1]["source"] == {
            "type": "base64",
            "media_type": "image/png",
            "data": image.data,
        }
        transcript = json.loads(content[0]["text"])
    assert transcript["conversation"][0]["content"][-1] == {"type": "image_attachment", "number": 1}


def test_envelope_requires_empty_calls_without_tools_and_has_output_bound():
    with pytest.raises(ModelError):
        _envelope({"text": "x", "tool_calls": [{"name": "read_file", "arguments": "{}"}]}, [], 1000)
    with pytest.raises(ModelError):
        _envelope({"text": "x" * 1000, "tool_calls": []}, [], 100)


@pytest.mark.parametrize(
    "message",
    [
        "`[features].codex_hooks` is deprecated. Use `[features].hooks` instead.",
        "Model metadata for `test-model` not found. Defaulting to fallback metadata; warning.",
    ],
)
async def test_only_known_codex_startup_warnings_are_nonfatal(transport, message):
    warning = {
        "type": "item.completed",
        "item": {
            "type": "error",
            "message": message,
        },
    }
    transport.fixture = Fixture([warning, *completed()])
    events = [event async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL])]
    assert events[-1].data == {"reason": "tool_calls"}
    warning["item"]["message"] = "Different failure, not safe to ignore."
    transport.fixture = Fixture([warning, *completed()])
    with pytest.raises(ModelError, match="reported an error"):
        _ = [event async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL])]


@pytest.mark.parametrize(
    "provider,event",
    [
        ("codex", {"type": "new_execution_action"}),
        ("claude-code", {"type": "tool_progress"}),
        ("claude-code", {"type": "system", "subtype": "hook_started"}),
        (
            "claude-code",
            {
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "unexpected"}]},
            },
        ),
    ],
)
async def test_unknown_native_actions_are_not_silently_accepted(provider, event, transport):
    transport.fixture = Fixture([event, *completed(provider)])
    with pytest.raises(ModelError):
        _ = [item async for item in NativeCLIAdapter(config(provider)).stream("system", [], [TOOL])]
    assert transport.fixture.closed


async def test_claude_lifecycle_metadata_does_not_disable_structured_tools(transport):
    transport.fixture = Fixture(
        [
            *(
                {"type": "system", "subtype": kind}
                for kind in (
                    "ui_invalidate",
                    "init",
                    "status",
                    "thinking_tokens",
                    "api_retry",
                    "compact_boundary",
                    "informational",
                    "notification",
                )
            ),
            *completed("claude-code"),
        ]
    )
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    assert events[-1].data == {"reason": "tool_calls"}


def structured_call(identifier, *, partial=False):
    block = {"type": "tool_use", "name": "StructuredOutput", "id": identifier}
    if partial:
        return {
            "type": "stream_event",
            "event": {"type": "content_block_start", "content_block": block},
        }
    return {"type": "assistant", "message": {"content": [block]}}


def structured_result(identifier, **values):
    return {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": identifier, **values}]},
    }


@pytest.mark.parametrize("partial", [False, True])
async def test_claude_structured_acknowledgement_can_precede_its_call_frame(transport, partial):
    transport.fixture = Fixture(
        [
            structured_result("output-1"),
            structured_call("output-1", partial=partial),
            *completed("claude-code"),
        ]
    )
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    assert [event.type for event in events].count("tool_call") == 1
    assert events[-1].data == {"reason": "tool_calls"}


async def test_claude_structured_retries_and_duplicate_acknowledgements_emit_one_envelope(
    transport,
):
    transport.fixture = Fixture(
        [
            structured_call("retry-1", partial=True),
            structured_call("retry-1"),
            structured_result("retry-1", is_error=True),
            structured_result("retry-1", is_error=True),
            structured_result("output-2"),
            structured_call("output-2"),
            *completed("claude-code"),
        ]
    )
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    assert [event.type for event in events].count("tool_call") == 1


async def test_claude_unmatched_acknowledgement_rejects_the_entire_response(transport):
    transport.fixture = Fixture([structured_result("PRIVATE-REFERENCE"), *completed("claude-code")])
    events = []
    with pytest.raises(ModelError, match="1 unmatched reference") as raised:
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL]):
            events.append(event)
    assert events == []
    assert "PRIVATE-REFERENCE" not in str(raised.value)
    assert transport.fixture.closed


async def test_claude_delayed_result_cannot_authorize_a_native_action(transport):
    native_action = structured_call("native-command")
    native_action["message"]["content"][0]["name"] = "Bash"
    transport.fixture = Fixture(
        [structured_result("native-command"), native_action, *completed("claude-code")]
    )
    events = []
    with pytest.raises(ModelError, match="unsupported action"):
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL]):
            events.append(event)
    assert events == []


async def test_claude_synthetic_text_is_not_treated_as_a_tool_acknowledgement(transport):
    transport.fixture = Fixture(
        [
            {
                "type": "user",
                "isSynthetic": True,
                "message": {"content": [{"type": "text", "text": "PRIVATE-PROMPT"}]},
            },
            *completed("claude-code"),
        ]
    )
    events = []
    with pytest.raises(ModelError, match="user-message block \\(text\\)") as raised:
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL]):
            events.append(event)
    assert events == []
    assert "PRIVATE-PROMPT" not in str(raised.value)


async def test_claude_reports_observed_context_from_one_resolved_model(transport):
    replies = completed("claude-code")
    replies[-1]["modelUsage"] = {
        "claude-opus-observed": {"contextWindow": 200000, "maxOutputTokens": 32000}
    }
    transport.fixture = Fixture(replies)
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    context = events[0]
    assert context.type == "model_context"
    assert context.data["model"] == "native:claude-code:test-model"
    assert context.data["resolved_model"] == "claude-opus-observed"
    assert context.data["context_limits"]["runtime_context_tokens"] == 200000
    assert context.data["context_limits"]["max_output_tokens"] == 32000
    assert context.data["context_limits"]["model_max_tokens"] is None


@pytest.mark.parametrize(
    "model_usage",
    [
        {},
        [],
        {"one": {"contextWindow": 200000}, "two": {"contextWindow": 1000000}},
        {"one": {"contextWindow": True, "maxOutputTokens": -1}},
        {"one": {"contextWindow": "200000", "maxOutputTokens": float("inf")}},
        {"one": {"contextWindow": 1 << 60}},
        {"one\nPRIVATE": {"contextWindow": 200000}},
    ],
)
async def test_claude_context_ignores_ambiguous_or_invalid_metadata(transport, model_usage):
    replies = completed("claude-code")
    replies[-1]["modelUsage"] = model_usage
    transport.fixture = Fixture(replies)
    events = [
        event
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL])
    ]
    assert all(event.type != "model_context" for event in events)
    assert events[-1].data == {"reason": "tool_calls"}


async def test_claude_context_is_not_exposed_before_response_validation(transport):
    replies = completed("claude-code", envelope={"text": "wrong fields"})
    replies[-1]["modelUsage"] = {"one": {"contextWindow": 200000}}
    transport.fixture = Fixture(replies)
    events = []
    with pytest.raises(ModelError, match="invalid or oversized"):
        async for event in NativeCLIAdapter(config("claude-code")).stream("system", [], [TOOL]):
            events.append(event)
    assert events == []


async def test_account_model_unavailability_has_safe_actionable_error(transport):
    transport.fixture = Fixture(
        [
            {
                "type": "error",
                "message": json.dumps(
                    {
                        "error": {"code": "model_not_found", "message": "PRIVATE-PROVIDER-BODY"},
                    }
                ),
            }
        ]
    )
    with pytest.raises(ModelError, match="unavailable for the signed-in") as raised:
        _ = [event async for event in NativeCLIAdapter(config()).stream("system", [], [TOOL])]
    assert "PRIVATE-PROVIDER-BODY" not in str(raised.value)


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_preflight_requires_subscription_without_mutating_auth(
    provider, tmp_path, monkeypatch
):
    calls = []
    rpc = SimpleNamespace(close=None)

    async def noop(*args, **kwargs):
        calls.append((args, kwargs))

    async def opened(*args, **kwargs):
        calls.append((args, kwargs))
        return rpc

    async def account(*args, **kwargs):
        return {"authenticated": True, "auth_kind": "api"}

    async def disabled(*args, **kwargs):
        return {}

    rpc.close = noop
    monkeypatch.setattr("smok.models.native_cli.shutil.which", lambda _: "/official/cli")
    monkeypatch.setattr("smok.models.native_cli.native.inspect", noop)
    monkeypatch.setattr("smok.models.native_cli.native.require_codex_readonly_exec", noop)
    monkeypatch.setattr("smok.models.native_cli.native.codex_open", opened)
    monkeypatch.setattr("smok.models.native_cli.native.codex_account", account)
    monkeypatch.setattr("smok.models.native_cli.native.claude_account", account)
    monkeypatch.setattr("smok.models.native_cli.native.codex_disabled_mcp", disabled)
    with pytest.raises(ModelError, match="subscription account"):
        await NativeCLIAdapter(config(provider))._preflight(tmp_path)
    assert calls
    assert "forced_login_method" not in str(calls)


def test_native_selector_and_model_must_match():
    with pytest.raises(ValueError):
        NativeCLIAdapter(replace(config(), model="different"))


@pytest.fixture
def native_preflight(monkeypatch):
    state = SimpleNamespace(
        version="2.1.295 (Native CLI)", identity="a" * 64, closed=False, generated=False
    )

    async def inspect(*args, **kwargs):
        return state.version

    async def account(*args, **kwargs):
        return {
            "authenticated": True,
            "auth_kind": "subscription",
            "context_identity": state.identity,
        }

    async def close():
        state.closed = True

    async def opened(*args, **kwargs):
        return SimpleNamespace(close=close)

    async def noop(*args, **kwargs):
        return {}

    async def generation(*args, **kwargs):
        state.generated = True
        raise AssertionError("Unexpected model generation")

    monkeypatch.setattr("smok.models.native_cli._program", lambda _: ["/official/cli"])
    monkeypatch.setattr(native, "inspect", inspect)
    monkeypatch.setattr(native, "codex_account", account)
    monkeypatch.setattr(native, "claude_account", account)
    monkeypatch.setattr(native, "codex_open", opened)
    monkeypatch.setattr(native, "require_codex_readonly_exec", noop)
    monkeypatch.setattr(native, "codex_disabled_mcp", noop)
    monkeypatch.setattr("smok.models.native_cli.Lines.open", generation)
    return state


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_preflight_accepts_matching_verified_identity(provider, tmp_path, native_preflight):
    state = native_preflight
    identity = hashlib.sha256(json.dumps([state.identity, state.version]).encode()).hexdigest()
    adapter = NativeCLIAdapter(config(provider, context_identity=identity))
    state.version = f"  {state.version}  "
    assert await adapter._preflight(tmp_path) == (["/official/cli"], {})
    assert not state.generated
    assert state.closed is (provider == "codex")


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
@pytest.mark.parametrize(
    "changed, value",
    [
        ("identity", "b" * 64),
        ("identity", None),
        ("identity", "private-account"),
        ("version", "2.1.296 (Native CLI)"),
        ("version", None),
        ("version", "unknown"),
    ],
)
async def test_preflight_rejects_account_or_cli_change_before_generation(
    provider, changed, value, native_preflight
):
    state = native_preflight
    identity = hashlib.sha256(json.dumps([state.identity, state.version]).encode()).hexdigest()
    adapter = NativeCLIAdapter(config(provider, context_identity=identity))
    setattr(state, changed, value)
    events = []
    with pytest.raises(
        ModelError, match="Account or CLI changed. Refresh model connections"
    ) as raised:
        async for event in adapter.stream("private prompt", [], []):
            events.append(event)
    assert events == [] and not state.generated
    assert state.closed is (provider == "codex")
    assert "private" not in str(raised.value)


@pytest.mark.parametrize("provider", ["codex", "claude-code"])
async def test_first_request_without_bound_identity_remains_usable(
    provider, tmp_path, native_preflight
):
    native_preflight.identity = None
    adapter = NativeCLIAdapter(config(provider))
    assert await adapter._preflight(tmp_path) == (["/official/cli"], {})


@pytest.mark.parametrize(
    "working, requested, mode",
    [
        (828_400, 872_000, "auto"),
        (190_000, 200_000, "manual"),
    ],
)
def test_codex_requests_raw_capacity_without_applying_usable_percentage_twice(
    tmp_path, working, requested, mode
):
    adapter = NativeCLIAdapter(
        config(
            context_window=working,
            context_mode=mode,
            context_limits={
                "model_max_tokens": 872_000,
                "requested_context_tokens": requested,
                "working_tokens": working,
                "effective_context_percent": 95,
            },
        )
    )
    argv = adapter._command(["codex"], {}, tmp_path, "system", [])
    overrides = [argv[index + 1] for index, value in enumerate(argv) if value == "-c"]
    assert [value for value in overrides if value.startswith("model_context_window=")] == [
        f"model_context_window={requested}"
    ]
    assert "model_context_window" not in native.CODEX_CONFIG


@pytest.mark.parametrize(
    "limits",
    [
        {},
        None,
        [],
        {"requested_context_tokens": 872_000},
        {"model_max_tokens": 872_000},
        {"model_max_tokens": 872_000, "requested_context_tokens": 900_000},
        {"model_max_tokens": 872_000, "requested_context_tokens": True},
        {"model_max_tokens": 872_000, "requested_context_tokens": "872000 -c unsafe=true"},
        {"model_max_tokens": 872_000, "requested_context_tokens": 0},
        {"model_max_tokens": 872_000, "requested_context_tokens": -1},
        {"model_max_tokens": 872_000, "requested_context_tokens": 5000.0},
        {"model_max_tokens": True, "requested_context_tokens": 1},
        {"model_max_tokens": "872000", "requested_context_tokens": 5000},
        {"model_max_tokens": 16_777_217, "requested_context_tokens": 16_777_217},
    ],
)
def test_codex_does_not_override_context_without_valid_reported_capacity(tmp_path, limits):
    adapter = NativeCLIAdapter(config(context_limits=limits))
    argv = adapter._command(["codex"], {}, tmp_path, "system", [])
    assert not any(value.startswith("model_context_window=") for value in argv)


def test_claude_never_receives_codex_context_override(tmp_path):
    adapter = NativeCLIAdapter(
        config(
            "claude-code",
            context_limits={
                "model_max_tokens": 872_000,
                "requested_context_tokens": 872_000,
            },
        )
    )
    argv = adapter._command(["claude"], {}, tmp_path, "system", [])
    assert not any("model_context_window" in value for value in argv)
