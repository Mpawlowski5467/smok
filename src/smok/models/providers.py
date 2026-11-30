"""Explicit API connection presets and bounded, generation-free model discovery.

A listed model is not a claim about tool/image support or account entitlement.
Subscription CLI connections are deliberately separate from these API routes.
"""

import asyncio
import ipaddress
import json
from importlib.resources import files
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import yaml

from smok.models.context_limits import provider_context_limits, token_limit
from smok.models.profiles import ModelConfig

DISCOVERY_SECONDS = 5
MAX_DISCOVERY_BYTES = 8_000_000
MAX_DISCOVERY_MODELS = 2000
MAX_DISCOVERY_PAGES = 10
CONTEXT_DISCOVERY_SECONDS = 2

# Endpoints live in profiles.yaml; these are documentation and presentation only.
_CATALOG = {
    "ollama": (
        "Ollama",
        "https://docs.ollama.com/openai",
        "Local server; install models separately.",
    ),
    "local": (
        "Local compatible server",
        "https://lmstudio.ai/docs/developer/openai-compat",
        "Configure the local server URL.",
    ),
    "openai": (
        "OpenAI API / Codex API models",
        "https://developers.openai.com/api/docs/guides/migrate-to-responses",
        "Native Responses API. API billing is separate from ChatGPT/Codex subscriptions.",
    ),
    "openai-chat": (
        "OpenAI API — Chat Completions",
        "https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create",
        "Legacy Chat Completions route; model compatibility varies.",
    ),
    "anthropic": (
        "Anthropic API",
        "https://platform.claude.com/docs/en/api/models/list",
        "API key required; eligible linked plans may include API credits.",
    ),
    "gemini": (
        "Google Gemini API",
        "https://ai.google.dev/gemini-api/docs/openai",
        "Gemini API key through the documented OpenAI-compatible endpoint.",
    ),
    "xai": (
        "xAI",
        "https://docs.x.ai/developers/rest-api-reference/inference/models",
        "API account and compatible tool-capable model required.",
    ),
    "mistral": (
        "Mistral",
        "https://docs.mistral.ai/api/endpoint/models",
        "API account and compatible tool-capable model required.",
    ),
    "deepseek": (
        "DeepSeek",
        "https://api-docs.deepseek.com/api/list-models/",
        "API account and compatible tool-capable model required.",
    ),
    "moonshot": (
        "Moonshot / Kimi",
        "https://platform.kimi.ai/docs/api/chat",
        "International API endpoint; regional accounts may require a URL override.",
    ),
    "zai": (
        "Z.ai",
        "https://docs.z.ai/api-reference/introduction",
        "General API endpoint; Coding Plan subscriptions use a separate endpoint.",
    ),
    "openrouter": (
        "OpenRouter",
        "https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties",
        "Catalog entries do not guarantee account/provider availability or tool support.",
    ),
    "together": (
        "Together AI",
        "https://docs.together.ai/docs/inference/openai-compatibility",
        "Compatible inference gateway; select a tool-capable model.",
    ),
    "fireworks": (
        "Fireworks AI",
        "https://docs.fireworks.ai/tools-sdks/openai-compatibility",
        "Use the full model/deployment ID. Model discovery may be unavailable.",
    ),
    "groq": (
        "Groq",
        "https://console.groq.com/docs/openai",
        "Compatible inference gateway; model capabilities vary.",
    ),
    "cerebras": (
        "Cerebras",
        "https://inference-docs.cerebras.ai/resources/openai",
        "Compatible inference gateway; model capabilities vary.",
    ),
    "custom": (
        "Custom compatible API",
        "https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create",
        "Supply the endpoint and model ID. Remote cost is unknown unless prices are configured.",
    ),
}

# Provider-owned account/key pages. These are never supplied by a browser request.
_CONSOLES = {
    "openai": "https://platform.openai.com/api-keys",
    "openai-chat": "https://platform.openai.com/api-keys",
    "anthropic": "https://platform.claude.com/settings/keys",
    "gemini": "https://aistudio.google.com/apikey",
    "xai": "https://console.x.ai",
    "mistral": "https://console.mistral.ai/api-keys/",
    "deepseek": "https://platform.deepseek.com/api_keys",
    "moonshot": "https://platform.kimi.ai/console/api-keys",
    "zai": "https://z.ai/manage-apikey/apikey-list",
    "openrouter": "https://openrouter.ai/keys",
    "together": "https://api.together.ai/settings/projects/~current/api-keys",
    "fireworks": "https://app.fireworks.ai/settings/users/api-keys",
    "groq": "https://console.groq.com/keys",
    "cerebras": "https://cloud.cerebras.ai/platform/api-keys",
}
_NATIVE = {"openai": "codex", "openai-chat": "codex", "anthropic": "claude-code"}


def provider_catalog():
    """Return public presets without reading environment variables or credentials."""
    profiles = yaml.safe_load(files("smok.models").joinpath("profiles.yaml").read_text())
    return [
        {
            "id": identifier,
            "label": label,
            "adapter": profile["adapter"],
            "base_url": profile["base_url"],
            "api_key_env": profile["api_key_env"],
            "key_required": profile.get("key_required", False),
            "local": profile.get("local", False),
            "auth": "none" if profile.get("local", False) else "api_key",
            "discovery": True,
            "docs_url": docs,
            "note": note,
            "auth_methods": (
                ["account", "api_key"]
                if identifier in _NATIVE or identifier == "openrouter"
                else ["api_key"]
                if identifier in _CONSOLES
                else []
            ),
            "native_provider": _NATIVE.get(identifier),
            "console_url": _CONSOLES.get(identifier),
            "account_label": (
                "Sign in with Anthropic"
                if identifier == "anthropic"
                else "Sign in with OpenRouter"
                if identifier == "openrouter"
                else "Sign in with OpenAI"
                if identifier in _NATIVE
                else None
            ),
        }
        for identifier, (label, docs, note) in _CATALOG.items()
        for profile in [profiles["providers"][identifier]]
    ]


class DiscoveryError(ValueError):
    """Public error without provider body, endpoint query, or credential content."""

    def __init__(self, kind, detail, *, status_code=None):
        super().__init__(detail)
        self.kind, self.status_code = kind, status_code


def _loopback_hostname(hostname):
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname or "").is_loopback
    except ValueError:
        return False


def _metadata_identifier(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 512
        and value.strip() == value
        and not any(ord(character) < 32 for character in value)
    )


async def _context_models(client, config, key, models, *, remaining_bytes, deadline):
    """Supplement compatible IDs with native metadata from the same known route.

    This optional read cannot add model choices, change endpoints, load a model,
    or hide a valid compatible catalog if unsupported, slow or malformed.
    """
    if not models or remaining_bytes <= 0:
        return
    provider = config.name.partition("/")[0]
    parsed = urlsplit(config.base_url)
    google = (
        provider == "gemini"
        and parsed.scheme == "https"
        and parsed.hostname == "generativelanguage.googleapis.com"
        and parsed.port in {None, 443}
        and parsed.path.rstrip("/") == "/v1beta/openai"
        and bool(key)
    )
    studio = (
        config.local
        and provider in {"local", "custom"}
        and _loopback_hostname(parsed.hostname)
        and parsed.path.rstrip("/").endswith("/v1")
    )
    if not google and not studio:
        return
    duration = min(CONTEXT_DISCOVERY_SECONDS, deadline - asyncio.get_running_loop().time() - 0.05)
    if duration <= 0:
        return
    used = 0

    async def get(path, headers, query):
        nonlocal used
        endpoint = urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(query), ""))
        async with client.stream("GET", endpoint, headers=headers) as response:
            if response.status_code != 200:
                return response.status_code, None
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                used += len(chunk)
                if used > remaining_bytes:
                    raise ValueError("Context metadata size limit")
                raw.extend(chunk)
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Invalid context metadata")
            return 200, value

    reported = {}
    conflicts = set()

    def add(identifier, limits):
        if not _metadata_identifier(identifier) or identifier in conflicts:
            return
        if identifier in reported and reported[identifier] != limits:
            reported.pop(identifier)
            conflicts.add(identifier)
            return
        reported[identifier] = limits

    try:
        async with asyncio.timeout(duration):
            if google:
                query = [
                    (k, v) for k, v in parse_qsl(parsed.query) if k not in {"pageToken", "pageSize"}
                ]
                query.append(("pageSize", "1000"))
                cursor, cursors, seen = None, set(), 0
                for _ in range(MAX_DISCOVERY_PAGES):
                    status, page = await get(
                        "/v1beta/models",
                        {"x-goog-api-key": key},
                        query + ([("pageToken", cursor)] if cursor else []),
                    )
                    if status != 200:
                        return
                    entries = page.get("models")
                    if not isinstance(entries, list):
                        return
                    for entry in entries:
                        seen += 1
                        if seen > MAX_DISCOVERY_MODELS:
                            break
                        if not isinstance(entry, dict):
                            continue
                        identifier = entry.get("name")
                        if not _metadata_identifier(identifier) or not identifier.startswith(
                            "models/"
                        ):
                            continue
                        limits = provider_context_limits("gemini", entry)
                        if limits["model_max_tokens"] is not None:
                            limits["model_max_source"] = "Gemini /v1beta/models: inputTokenLimit"
                        if limits["max_output_tokens"] is not None:
                            limits["output_source"] = "Gemini /v1beta/models: outputTokenLimit"
                        add(identifier, limits)
                        add(identifier.removeprefix("models/"), limits)
                    cursor = page.get("nextPageToken")
                    if not cursor or seen >= MAX_DISCOVERY_MODELS:
                        break
                    if not _metadata_identifier(cursor) or cursor in cursors:
                        break
                    cursors.add(cursor)
            else:
                prefix = parsed.path.rstrip("/").removesuffix("/v1")
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                query = parse_qsl(parsed.query)
                status, page = await get(prefix + "/api/v1/models", headers, query)
                legacy = status in {404, 405, 501}
                if legacy:
                    status, page = await get(prefix + "/api/v0/models", headers, query)
                if status != 200:
                    return
                entries = page.get("data" if legacy else "models")
                if not isinstance(entries, list):
                    return
                for entry in entries[:MAX_DISCOVERY_MODELS]:
                    if not isinstance(entry, dict):
                        continue
                    identifier = entry.get("id" if legacy else "key")
                    if not _metadata_identifier(identifier):
                        continue
                    limits = provider_context_limits("local", entry)
                    if limits["model_max_tokens"] is not None:
                        limits["model_max_source"] = "LM Studio model metadata: max_context_length"
                    if legacy:
                        add(identifier, limits)
                        continue
                    instances = entry.get("loaded_instances", [])
                    if not isinstance(instances, list):
                        continue
                    keyed_limits = None
                    for instance in instances[:MAX_DISCOVERY_MODELS]:
                        if not isinstance(instance, dict) or not _metadata_identifier(
                            instance.get("id")
                        ):
                            continue
                        settings = instance.get("config")
                        allocation = (
                            token_limit(settings.get("context_length"), minimum=1024)
                            if isinstance(settings, dict)
                            else None
                        )
                        loaded_limits = dict(limits)
                        if allocation is not None:
                            loaded_limits.update(
                                runtime_context_tokens=allocation,
                                runtime_source="LM Studio /api/v1/models: loaded instance",
                            )
                        if instance["id"] == identifier:
                            if keyed_limits is not None and keyed_limits != loaded_limits:
                                reported.pop(identifier, None)
                                conflicts.add(identifier)
                            keyed_limits = loaded_limits
                        else:
                            add(instance["id"], loaded_limits)
                    add(identifier, keyed_limits or limits)
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        TimeoutError,
        ValueError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        return
    for model in models:
        limits = reported.get(model["id"])
        if limits and any(value is not None for value in limits.values()):
            existing = model.get("context_limits", {})
            # A compatible endpoint's explicit fields remain authoritative for
            # that route; only fill its unreported native facts.
            model["context_limits"] = {
                **limits,
                **{key: value for key, value in existing.items() if value is not None},
            }


async def discover_models(
    config: ModelConfig, key: str | None, *, transport=None, max_bytes=MAX_DISCOVERY_BYTES
):
    """GET a bounded catalog; never generate tokens, follow redirects, or download models."""
    if config.adapter not in {"openai_compat", "openai_responses", "anthropic", "ollama"}:
        raise DiscoveryError("unsupported", "Model discovery is unavailable for this adapter.")
    if config.key_required and not key:
        raise DiscoveryError("credentials", "Configure the required API key first.")
    parsed = urlsplit(config.base_url)
    if parsed.hostname == "api.example.invalid":
        raise DiscoveryError("invalid", "Configure the custom API endpoint first.")
    endpoint = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path.rstrip("/") + "/models", parsed.query, "")
    )
    native = config.adapter == "anthropic"
    headers = (
        {"anthropic-version": "2023-06-01", **({"x-api-key": key} if key else {})}
        if native
        else {"Authorization": f"Bearer {key}"}
        if key
        else {}
    )
    provider = config.name.partition("/")[0]
    models, seen, cursors, used_bytes = [], set(), set(), 0
    deadline = asyncio.get_running_loop().time() + DISCOVERY_SECONDS
    try:
        async with asyncio.timeout(DISCOVERY_SECONDS):
            async with httpx.AsyncClient(
                timeout=DISCOVERY_SECONDS,
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client:

                async def finish(truncated):
                    await _context_models(
                        client,
                        config,
                        key,
                        models,
                        remaining_bytes=max_bytes - used_bytes,
                        deadline=deadline,
                    )
                    return {"provider": provider, "models": models, "truncated": truncated}

                for _page in range(MAX_DISCOVERY_PAGES):
                    async with client.stream("GET", endpoint, headers=headers) as response:
                        status = response.status_code
                        if status in {404, 405, 501}:
                            raise DiscoveryError(
                                "unsupported",
                                "This endpoint does not offer model discovery.",
                                status_code=status,
                            )
                        if status != 200:
                            raise DiscoveryError(
                                "http",
                                f"Model discovery returned HTTP {status}; "
                                "redirects are not followed.",
                                status_code=status,
                            )
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            used_bytes += len(chunk)
                            if used_bytes > max_bytes:
                                raise ValueError("Size limit")
                            raw.extend(chunk)
                        data = json.loads(raw)
                    entries = data.get("data") if isinstance(data, dict) else data
                    if not isinstance(entries, list):
                        raise ValueError("Invalid catalog")
                    for entry in entries:
                        identifier = entry.get("id") if isinstance(entry, dict) else None
                        if (
                            not isinstance(identifier, str)
                            or not identifier.strip()
                            or len(identifier) > 512
                            or any(ord(c) < 32 for c in identifier)
                        ):
                            raise ValueError("Invalid model ID")
                        if identifier not in seen:
                            if len(models) >= MAX_DISCOVERY_MODELS:
                                return await finish(True)
                            item = {"id": identifier, "selector": f"{provider}/{identifier}"}
                            limits = provider_context_limits(provider, entry)
                            if any(value is not None for value in limits.values()):
                                item["context_limits"] = limits
                            models.append(item)
                            seen.add(identifier)
                    more = data.get("has_more", False) if isinstance(data, dict) else False
                    if not isinstance(more, bool):
                        raise ValueError("Invalid pagination")
                    if not native or not more:
                        return await finish(more)
                    cursor = data.get("last_id")
                    if (
                        not isinstance(cursor, str)
                        or not cursor
                        or len(cursor) > 512
                        or cursor in cursors
                    ):
                        raise ValueError("Invalid pagination")
                    cursors.add(cursor)
                    query = [
                        (k, v) for k, v in parse_qsl(parsed.query) if k not in {"after_id", "limit"}
                    ]
                    query += [("after_id", cursor), ("limit", "100")]
                    endpoint = urlunsplit(
                        (
                            parsed.scheme,
                            parsed.netloc,
                            parsed.path.rstrip("/") + "/models",
                            urlencode(query),
                            "",
                        )
                    )
                return await finish(True)
    except DiscoveryError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise DiscoveryError(
            "invalid", "The endpoint returned an invalid or oversized model catalog."
        ) from exc
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
        raise DiscoveryError(
            "connection", "Could not obtain a model catalog within the bounded connection check."
        ) from exc
