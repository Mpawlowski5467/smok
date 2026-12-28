"""Streaming adapters. No terminal or UI dependencies belong here."""

from smok.models.anthropic import AnthropicAdapter
from smok.models.base import ModelAdapter
from smok.models.context_limits import apply_context_limits
from smok.models.openai_compat import OpenAICompatibleAdapter
from smok.models.openai_responses import OpenAIResponsesAdapter
from smok.models.profiles import ModelConfig


def create_adapter(config: ModelConfig) -> ModelAdapter:
    config = apply_context_limits(config)
    if config.adapter == "ollama":
        from smok.models.ollama import OllamaAdapter

        return OllamaAdapter(config)
    if config.adapter == "native_cli":
        from smok.models.native_cli import NativeCLIAdapter

        return NativeCLIAdapter(config)
    if config.adapter == "anthropic":
        return AnthropicAdapter(config)
    if config.adapter == "openai_responses":
        return OpenAIResponsesAdapter(config)
    return OpenAICompatibleAdapter(config)
