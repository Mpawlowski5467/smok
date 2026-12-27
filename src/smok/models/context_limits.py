"""Bounded context metadata, kept separate from Smok's chosen working budget.

These parsers use reported fields, not names or model-family guesses. Unknown
capacity stays unknown. In particular, Ollama's trained maximum, model parameter
and currently loaded allocation describe three different things.
"""

import re
from dataclasses import replace

MAX_CONTEXT_TOKENS = 16_777_216
_FIELDS = (
    "model_max_tokens",
    "model_max_source",
    "runtime_context_tokens",
    "runtime_source",
    "runtime_configured_tokens",
    "runtime_configured_source",
    "max_output_tokens",
    "output_source",
    "effective_context_percent",
)


def apply_context_limits(config, metadata=None):
    """Resolve metadata into a model config while keeping facts distinct from policy."""
    previous = _dict(config.context_limits)
    metadata = previous if metadata is None else _dict(metadata)
    manual = (
        token_limit(previous.get("manual_context_tokens"), minimum=1024)
        if config.context_mode == previous.get("mode") == "manual"
        else None
    )
    limits = resolve_context_limits(
        metadata,
        context_window=manual or config.context_window,
        max_output_tokens=token_limit(previous.get("configured_output_tokens"))
        or config.max_output_tokens,
        mode=config.context_mode,
        local=config.local,
        request_context=(
            config.adapter == "ollama"
            or (
                config.adapter == "native_cli"
                and config.name.startswith("native:codex:")
                and token_limit(metadata.get("model_max_tokens"), minimum=1024) is not None
            )
        ),
    )
    if config.context_mode == "manual" and previous.get("tested") is True:
        limits["tested"] = True  # Whose limit it is stays known when a report changes it.
    return replace(
        config,
        context_window=limits["working_tokens"],
        max_output_tokens=limits["output_reserve_tokens"],
        context_limits=limits,
    )


def token_limit(value, *, minimum=1):
    """Do not coerce booleans, floats, numeric strings or unbounded provider data."""
    return value if type(value) is int and minimum <= value <= MAX_CONTEXT_TOKENS else None


def empty_limits():
    return dict.fromkeys(_FIELDS)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _first_limit(row, names, *, minimum=1024):
    for name in names:
        value = token_limit(row.get(name), minimum=minimum)
        if value is not None:
            return value, name
    return None, None


def ollama_context_limits(show, loaded=None):
    """Parse /api/show and one matching /api/ps row; neither loads a model."""
    result = empty_limits()
    show, loaded = _dict(show), _dict(loaded)
    info = _dict(show.get("model_info"))
    architecture = info.get("general.architecture")
    if isinstance(architecture, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", architecture):
        field = f"{architecture}.context_length"
        maximum = token_limit(info.get(field), minimum=1024)
    else:
        # A single unambiguous architecture field is useful on older servers.
        candidates = [
            (key, token_limit(value, minimum=1024))
            for key, value in list(info.items())[:4096]
            if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.context_length", key)
        ]
        candidates = [(key, value) for key, value in candidates if value is not None]
        field, maximum = candidates[0] if len(candidates) == 1 else (None, None)
    if maximum is not None:
        result.update(model_max_tokens=maximum, model_max_source=f"Ollama /api/show: {field}")

    parameters = show.get("parameters")
    configured = None
    if isinstance(parameters, str) and len(parameters) <= 65_536:
        matches = re.findall(r"(?m)^\s*num_ctx\s+(\d{1,8})\s*$", parameters)
        # Conflicting duplicate definitions are not a reliable allocation.
        if len(set(matches)) == 1:
            configured = token_limit(int(matches[0]), minimum=1024)
    elif isinstance(parameters, dict):
        configured = token_limit(parameters.get("num_ctx"), minimum=1024)
    if configured is not None:
        result.update(
            runtime_configured_tokens=configured,
            runtime_configured_source="Ollama model parameter: num_ctx",
        )
    allocation = token_limit(loaded.get("context_length"), minimum=1024)
    if allocation is not None:
        result.update(
            runtime_context_tokens=allocation, runtime_source="Ollama /api/ps: loaded allocation"
        )
    return result


def codex_context_limits(row, *, source="Installed Codex model catalog"):
    """Keep the CLI's overridable maximum distinct from its default window."""
    row, result = _dict(row), empty_limits()
    maximum, field = _first_limit(
        row, ("max_context_window", "maxContextWindow", "context_window", "contextWindow")
    )
    if maximum is not None:
        result.update(model_max_tokens=maximum, model_max_source=f"{source}: {field}")
    default, field = _first_limit(row, ("context_window", "contextWindow"))
    if default is not None:
        result.update(
            runtime_configured_tokens=default,
            runtime_configured_source=f"{source}: {field}",
        )
    percent = row.get("effective_context_window_percent", row.get("effectiveContextWindowPercent"))
    if type(percent) is int and 1 <= percent <= 100:
        result["effective_context_percent"] = percent
    output, field = _first_limit(row, ("max_output_tokens", "maxOutputTokens"), minimum=1)
    if output is not None:
        result.update(max_output_tokens=output, output_source=f"{source}: {field}")
    return result


def claude_usage_context_limits(row):
    """Parse one resolved-model modelUsage row from an actual native CLI result."""
    row, result = _dict(row), empty_limits()
    runtime = token_limit(row.get("contextWindow"), minimum=1024)
    output = token_limit(row.get("maxOutputTokens"))
    if runtime is not None:
        result.update(
            runtime_context_tokens=runtime,
            runtime_source="Claude Code result: contextWindow",
        )
    if output is not None:
        result.update(max_output_tokens=output, output_source="Claude Code result: maxOutputTokens")
    return result


def provider_context_limits(provider, row):
    """Read published model-list fields; an ordinary OpenAI ID alone proves no limit."""
    row, result = _dict(row), empty_limits()
    if provider == "anthropic":
        maximum, field = _first_limit(row, ("max_input_tokens",))
        output, output_field = _first_limit(row, ("max_tokens",), minimum=1)
    elif provider == "gemini":
        maximum, field = _first_limit(row, ("inputTokenLimit", "input_token_limit"))
        output, output_field = _first_limit(
            row, ("outputTokenLimit", "output_token_limit"), minimum=1
        )
    else:
        maximum, field = _first_limit(
            row, ("context_length", "context_window", "max_context_length", "max_model_len")
        )
        output, output_field = _first_limit(
            row, ("max_output_tokens", "max_completion_tokens"), minimum=1
        )
    if maximum is not None:
        result.update(model_max_tokens=maximum, model_max_source=f"Model endpoint: {field}")
    if output is not None:
        result.update(max_output_tokens=output, output_source=f"Model endpoint: {output_field}")
    if provider == "openrouter":
        top = _dict(row.get("top_provider"))
        runtime = token_limit(top.get("context_length"), minimum=1024)
        if runtime is not None:
            result.update(
                runtime_context_tokens=runtime,
                runtime_source="OpenRouter top_provider.context_length",
            )
        output = token_limit(top.get("max_completion_tokens"))
        if output is not None:
            result.update(
                max_output_tokens=output,
                output_source="OpenRouter top_provider.max_completion_tokens",
            )
    # LM Studio's REST metadata can distinguish maximum from loaded allocation.
    allocation, field = _first_limit(row, ("loaded_context_length",))
    if allocation is not None:
        result.update(runtime_context_tokens=allocation, runtime_source=f"Local runtime: {field}")
    return result


def resolve_context_limits(
    metadata,
    *,
    context_window=32768,
    max_output_tokens=4096,
    mode="auto",
    local=False,
    request_context=False,
):
    """Choose a bounded budget without mistaking an unknown maximum for a fact.

    request_context means the adapter sends requested_context_tokens to the
    runtime for this request. Remote native runtimes may reserve a percentage,
    so that raw request can exceed Smok's usable working budget. It does not
    mean that a model is already loaded at the requested value.
    Local auto mode reuses an observed/configured allocation, otherwise a bounded
    fallback; it never allocates a huge trained window merely because it exists.
    """
    metadata = _dict(metadata)
    result = empty_limits()
    for key in _FIELDS:
        value = metadata.get(key)
        if key.endswith("_source") or key == "runtime_source":
            result[key] = value[:240] if isinstance(value, str) else None
        elif key == "effective_context_percent":
            result[key] = value if type(value) is int and 1 <= value <= 100 else None
        else:
            result[key] = token_limit(value, minimum=1 if key == "max_output_tokens" else 1024)
    fallback = token_limit(context_window, minimum=1024) or 32768
    maximum = result["model_max_tokens"]
    runtime = result["runtime_context_tokens"]
    configured = result["runtime_configured_tokens"]
    percent = result["effective_context_percent"]
    cap = maximum * percent // 100 if maximum and percent else maximum
    notes = []
    mode = "manual" if mode == "manual" else "auto"
    if mode == "manual":
        working, source = fallback, "Manual working budget"
    elif request_context and not local and cap is not None:
        # The explicit per-call override replaces the CLI default/last allocation.
        # Percent is applied once, to the reported raw model maximum.
        working, source = cap, result["model_max_source"]
    elif local:
        choices = [
            (runtime, result["runtime_source"]),
            (configured, result["runtime_configured_source"]),
        ]
        known = [(value, source) for value, source in choices if value is not None]
        working, source = known[0] if known else (fallback, "Conservative local fallback")
    elif runtime is not None or cap is not None or configured is not None:
        candidates = [
            (runtime, result["runtime_source"]),
            (configured, result["runtime_configured_source"]),
            (cap, result["model_max_source"]),
        ]
        working, source = min(
            ((value, source) for value, source in candidates if value is not None),
            key=lambda item: item[0],
        )
    else:
        working, source = fallback, "Conservative fallback; capacity unreported"
    bounds = [
        value
        for value in (
            cap,
            None if request_context else runtime,
            None if request_context or local else configured,
        )
        if value is not None
    ]
    if bounds and working > min(bounds):
        working = min(bounds)
        notes.append("Working budget is capped by the reported model or runtime limit.")
    if maximum is None:
        notes.append("The model's supported maximum has not been reported.")
    if local and runtime is None:
        notes.append("No loaded context allocation was reported by the local runtime.")
    if request_context:
        notes.append(
            "Smok requests this context size for each call; no global model setting changes."
        )
    if percent and maximum:
        notes.append(
            f"The native catalog reserves {100 - percent}% of its reported context window."
        )
    output = token_limit(max_output_tokens) or 4096
    if result["max_output_tokens"]:
        output = min(output, result["max_output_tokens"])
    if output + 512 >= working:
        output = max(1, working // 4)
        notes.append("Output allowance was reduced to leave room for request context.")
    requested = None
    if request_context:
        requested = working
        if not local and percent:
            requested = (working * 100 + percent - 1) // percent
        if maximum is not None:
            requested = min(requested, maximum)
    result.update(
        mode=mode,
        manual_context_tokens=fallback if mode == "manual" else None,
        configured_output_tokens=token_limit(max_output_tokens) or 4096,
        working_tokens=working,
        output_reserve_tokens=output,
        requested_context_tokens=requested,
        source=source or "Reported context metadata",
        notes=notes,
    )
    return result
