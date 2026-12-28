from dataclasses import replace

import pytest

from smok.models.context_limits import (
    apply_context_limits,
    claude_usage_context_limits,
    codex_context_limits,
    ollama_context_limits,
    provider_context_limits,
    resolve_context_limits,
    token_limit,
)
from smok.models.profiles import resolve_model


@pytest.mark.parametrize("value", [True, False, 0, -1, 1.5, "65536", 2**64, None])
def test_untrusted_limits_are_not_coerced(value):
    assert token_limit(value) is None


def test_ollama_distinguishes_model_max_parameter_and_loaded_allocation():
    limits = ollama_context_limits(
        {
            "model_info": {
                "general.architecture": "qwen3",
                "qwen3.context_length": 262144,
                "clip.context_length": 77,
            },
            "parameters": "temperature 0.7\nnum_ctx 65536\nnum_predict 4096\n",
        },
        {"context_length": 32768},
    )
    assert limits["model_max_tokens"] == 262144
    assert limits["runtime_configured_tokens"] == 65536
    assert limits["runtime_context_tokens"] == 32768
    budget = resolve_context_limits(limits, local=True, request_context=True)
    assert budget["working_tokens"] == budget["requested_context_tokens"] == 32768
    assert budget["model_max_tokens"] == 262144


def test_ollama_does_not_select_a_random_architecture_or_conflicting_parameter():
    limits = ollama_context_limits(
        {
            "model_info": {"qwen3.context_length": 262144, "llama.context_length": 131072},
            "parameters": "num_ctx 32768\nnum_ctx 65536\n",
        }
    )
    assert limits["model_max_tokens"] is None
    assert limits["runtime_configured_tokens"] is None
    assert (
        ollama_context_limits({"model_info": {"qwen3.context_length": 262144}})["model_max_tokens"]
        == 262144
    )


def test_loaded_ollama_allocation_is_more_current_than_saved_default():
    limits = ollama_context_limits({"parameters": "num_ctx 8192\n"}, {"context_length": 65536})
    assert (
        resolve_context_limits(limits, local=True, request_context=True)["working_tokens"] == 65536
    )


def test_remote_configured_override_caps_both_auto_and_manual_budgets():
    limits = {
        "model_max_tokens": 272000,
        "effective_context_percent": 95,
        "runtime_configured_tokens": 100000,
        "runtime_configured_source": "Native CLI override",
    }
    assert resolve_context_limits(limits)["working_tokens"] == 100000
    assert (
        resolve_context_limits(limits, mode="manual", context_window=200000)["working_tokens"]
        == 100000
    )


def test_local_auto_does_not_allocate_the_entire_trained_window():
    budget = resolve_context_limits(
        {"model_max_tokens": 1_000_000}, local=True, request_context=True
    )
    assert budget["working_tokens"] == 32768
    assert budget["runtime_context_tokens"] is None
    assert budget["requested_context_tokens"] == 32768


def test_explicit_local_override_can_request_more_than_old_loaded_allocation():
    limits = ollama_context_limits(
        {"model_info": {"llama.context_length": 131072}}, {"context_length": 8192}
    )
    budget = resolve_context_limits(
        limits, mode="manual", context_window=65536, local=True, request_context=True
    )
    assert budget["working_tokens"] == 65536
    assert budget["runtime_context_tokens"] == 8192
    assert budget["mode"] == "manual"
    passive = resolve_context_limits(limits, mode="manual", context_window=65536, local=True)
    assert passive["working_tokens"] == 8192
    assert passive["requested_context_tokens"] is None


def test_manual_override_never_exceeds_known_model_maximum():
    budget = resolve_context_limits(
        {"model_max_tokens": 32768},
        mode="manual",
        context_window=262144,
        local=True,
        request_context=True,
    )
    assert budget["working_tokens"] == 32768
    assert budget["manual_context_tokens"] == 262144
    assert "capped" in " ".join(budget["notes"])


def test_codex_usable_percentage_and_unknown_output_are_distinct():
    metadata = codex_context_limits(
        {"context_window": 272000, "effective_context_window_percent": 95}
    )
    budget = resolve_context_limits(metadata, context_window=65536, max_output_tokens=8192)
    assert budget["model_max_tokens"] == 272000
    assert budget["working_tokens"] == 258400
    assert budget["max_output_tokens"] is None
    assert budget["output_reserve_tokens"] == 8192


@pytest.mark.parametrize(
    "row,maximum_field,default_field",
    [
        (
            {
                "max_context_window": 872000,
                "context_window": 272000,
                "effective_context_window_percent": 95,
            },
            "max_context_window",
            "context_window",
        ),
        (
            {
                "maxContextWindow": 872000,
                "contextWindow": 272000,
                "effectiveContextWindowPercent": 95,
            },
            "maxContextWindow",
            "contextWindow",
        ),
    ],
)
def test_codex_catalog_distinguishes_supported_maximum_from_cli_default(
    row, maximum_field, default_field
):
    metadata = codex_context_limits(row)
    assert metadata["model_max_tokens"] == 872000
    assert metadata["model_max_source"] == f"Installed Codex model catalog: {maximum_field}"
    assert metadata["runtime_configured_tokens"] == 272000
    assert (
        metadata["runtime_configured_source"] == f"Installed Codex model catalog: {default_field}"
    )
    config = apply_context_limits(resolve_model("native:codex:fixture"), metadata)
    assert config.context_window == 828400
    assert config.context_limits["requested_context_tokens"] == 872000
    assert config.context_limits["runtime_configured_tokens"] == 272000
    # A refresh resolves the raw facts again, not 95% of an already usable budget.
    assert apply_context_limits(config).context_window == 828400
    assert apply_context_limits(config).context_limits["requested_context_tokens"] == 872000


@pytest.mark.parametrize("invalid", [None, True, "872000", 0, -1, 2**63])
def test_codex_invalid_or_absent_maximum_falls_back_to_reported_default(invalid):
    metadata = codex_context_limits({"max_context_window": invalid, "context_window": 272000})
    assert metadata["model_max_tokens"] == metadata["runtime_configured_tokens"] == 272000
    assert metadata["model_max_source"] == "Installed Codex model catalog: context_window"


@pytest.mark.parametrize(
    "working,requested", [(200001, 210528), (828400, 872000), (900000, 872000)]
)
def test_codex_manual_budget_requests_enough_raw_context_without_exceeding_maximum(
    working, requested
):
    metadata = codex_context_limits(
        {
            "max_context_window": 872000,
            "context_window": 272000,
            "effective_context_window_percent": 95,
        }
    )
    metadata.update(runtime_context_tokens=100000, runtime_source="Previous CLI window")
    config = apply_context_limits(
        replace(
            resolve_model("native:codex:fixture"), context_mode="manual", context_window=working
        ),
        metadata,
    )
    assert config.context_window == min(working, 828400)
    assert config.context_limits["manual_context_tokens"] == working
    assert config.context_limits["requested_context_tokens"] == requested
    assert requested * 95 // 100 >= config.context_window
    repeated = apply_context_limits(config)
    assert repeated.context_window == config.context_window
    assert repeated.context_limits["requested_context_tokens"] == requested


@pytest.mark.parametrize("selector", ["native:claude-code:opus", "openai/gpt-fixture"])
def test_other_remote_routes_do_not_gain_codex_context_override(selector):
    metadata = {
        "model_max_tokens": 872000,
        "runtime_configured_tokens": 272000,
        "runtime_context_tokens": 200000,
        "effective_context_percent": 95,
    }
    config = apply_context_limits(resolve_model(selector), metadata)
    assert config.context_window == 200000
    assert config.context_limits["requested_context_tokens"] is None


def test_unknown_codex_maximum_does_not_enable_a_context_override():
    config = apply_context_limits(
        resolve_model("native:codex:fixture"),
        {"runtime_context_tokens": 100000, "runtime_configured_tokens": 200000},
    )
    assert config.context_window == 100000
    assert config.context_limits["requested_context_tokens"] is None
    assert config.context_limits["model_max_tokens"] is None


def test_ollama_raw_request_still_equals_its_working_budget():
    config = apply_context_limits(
        resolve_model("ollama/fixture"),
        {"model_max_tokens": 262144, "runtime_context_tokens": 32768},
    )
    assert config.context_window == config.context_limits["requested_context_tokens"] == 32768


def test_plain_model_name_and_family_are_not_capacity_evidence():
    limits = provider_context_limits("openai", {"id": "gpt-6-astra"})
    assert limits["model_max_tokens"] is None
    budget = resolve_context_limits(limits)
    assert budget["working_tokens"] == 32768
    assert budget["model_max_tokens"] is None
    assert "unreported" in budget["source"]
    assert claude_usage_context_limits({"model": "opus"})["runtime_context_tokens"] is None


def test_api_reported_limits_and_output_reserve():
    limits = provider_context_limits("anthropic", {"max_input_tokens": 200000, "max_tokens": 2048})
    budget = resolve_context_limits(limits, max_output_tokens=8192)
    assert budget["working_tokens"] == 200000
    assert budget["output_reserve_tokens"] == 2048
    gemini = provider_context_limits(
        "gemini", {"inputTokenLimit": 1048576, "outputTokenLimit": 65536}
    )
    assert gemini["model_max_tokens"] == 1048576
    assert gemini["max_output_tokens"] == 65536


def test_provider_route_limit_can_be_smaller_than_model_limit():
    limits = provider_context_limits(
        "openrouter",
        {
            "context_length": 131072,
            "top_provider": {"context_length": 65536, "max_completion_tokens": 2048},
        },
    )
    budget = resolve_context_limits(limits)
    assert budget["model_max_tokens"] == 131072
    assert budget["runtime_context_tokens"] == budget["working_tokens"] == 65536
    assert budget["output_reserve_tokens"] == 2048


def test_claude_observed_window_is_runtime_evidence_not_model_maximum():
    limits = claude_usage_context_limits({"contextWindow": 200000, "maxOutputTokens": 64000})
    budget = resolve_context_limits(limits, context_window=65536, max_output_tokens=8192)
    assert budget["runtime_context_tokens"] == budget["working_tokens"] == 200000
    assert budget["model_max_tokens"] is None


def test_tiny_runtime_reduces_output_reserve_and_keeps_request_room():
    budget = resolve_context_limits({"runtime_context_tokens": 2048}, max_output_tokens=8192)
    assert budget["working_tokens"] == 2048
    assert budget["output_reserve_tokens"] == 512


def test_equal_limit_sources_do_not_require_comparable_strings():
    budget = resolve_context_limits(
        {"model_max_tokens": 32768, "runtime_context_tokens": 32768, "runtime_source": "Runtime"}
    )
    assert budget["working_tokens"] == 32768


def test_manual_context_and_output_preferences_survive_repeated_metadata_refreshes():
    original = replace(
        resolve_model("local/example"),
        context_mode="manual",
        context_window=65536,
        max_output_tokens=8192,
    )
    small = apply_context_limits(original, {"runtime_context_tokens": 4096})
    assert small.context_window == 4096 and small.max_output_tokens == 1024
    assert small.context_limits["manual_context_tokens"] == 65536
    large = apply_context_limits(small, {"runtime_context_tokens": 131072})
    assert large.context_window == 65536 and large.max_output_tokens == 8192
