import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from smok.diagnostics import probe_model
from smok.models import create_adapter
from smok.models.openai_responses import OpenAIResponsesAdapter
from smok.models.profiles import resolve_model
from smok.models.providers import DiscoveryError, discover_models, provider_catalog


def test_catalog_is_explicit_and_remote_profiles_do_not_claim_free_usage(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://override.invalid/v1")
    catalog = provider_catalog()
    assert len(catalog) == len({p["id"] for p in catalog}) == 17
    for provider in catalog:
        config = resolve_model(provider["id"] + "/account/model-id")
        assert config.model == "account/model-id"
        assert config.adapter == provider["adapter"]
        assert config.local == provider["local"]
        assert not config.prices
        assert provider["base_url"] != "http://override.invalid/v1"
    assert resolve_model().name == "ollama/qwen3.6:27b"
    assert isinstance(
        create_adapter(resolve_model("openai/explicit-model")), OpenAIResponsesAdapter
    )
    assert resolve_model("openai-chat/explicit-model").adapter == "openai_compat"
    assert not resolve_model("custom/explicit-model").local


@pytest.mark.parametrize(
    "provider",
    [
        "openai",
        "openai-chat",
        "gemini",
        "xai",
        "mistral",
        "deepseek",
        "moonshot",
        "zai",
        "openrouter",
        "together",
        "fireworks",
        "groq",
        "cerebras",
        "local",
        "ollama",
    ],
)
async def test_catalog_discovery_is_get_only_and_preserves_model_ids(provider):
    config = resolve_model(provider + "/account/model")
    requests = []

    def handle(request):
        requests.append(request)
        assert request.method == "GET" and request.url.path.endswith("/models")
        if provider == "gemini" and request.url.path == "/v1beta/models":
            assert request.headers["x-goog-api-key"] == "test-only-key"
            assert "authorization" not in request.headers
            return httpx.Response(200, json={"models": []})
        assert request.headers["authorization"] == "Bearer test-only-key"
        if provider == "local" and request.url.path == "/api/v1/models":
            return httpx.Response(200, json={"models": []})
        entries = [{"id": "account/model"}, {"id": "account/model"}, {"id": "another"}]
        return httpx.Response(200, json=entries if provider == "together" else {"data": entries})

    data = await discover_models(config, "test-only-key", transport=httpx.MockTransport(handle))
    assert data == {
        "provider": provider,
        "models": [
            {"id": "account/model", "selector": provider + "/account/model"},
            {"id": "another", "selector": provider + "/another"},
        ],
        "truncated": False,
    }
    assert len(requests) == (2 if provider in {"gemini", "local"} else 1)


async def test_anthropic_native_discovery_pagination_and_diagnostics():
    requests = []

    def handle(request):
        requests.append(request)
        assert request.headers["x-api-key"] == "test-only-key"
        assert request.headers["anthropic-version"] == "2023-06-01"
        assert "authorization" not in request.headers
        second = request.url.params.get("after_id") == "first"
        return httpx.Response(
            200,
            json={
                "data": [{"id": "target" if second else "first"}],
                "has_more": not second,
                "last_id": "target" if second else "first",
            },
        )

    config = resolve_model("anthropic/target")
    data = await discover_models(config, "test-only-key", transport=httpx.MockTransport(handle))
    assert len(requests) == 2 and not data["truncated"]
    assert [m["id"] for m in data["models"]] == ["first", "target"]
    check = await probe_model(config, "test-only-key", transport=httpx.MockTransport(handle))
    assert check["status"] == "ok" and "not been tested" in check["detail"]


@pytest.mark.parametrize("status,kind", [(401, "http"), (404, "unsupported"), (302, "http")])
async def test_discovery_errors_are_safe_and_redirects_not_followed(status, kind):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            status,
            text="secret-provider-body",
            headers={"location": "https://elsewhere.invalid/models"},
        )

    with pytest.raises(DiscoveryError) as raised:
        await discover_models(
            resolve_model("openai/test"), "secret-key", transport=httpx.MockTransport(handle)
        )
    assert raised.value.kind == kind and raised.value.status_code == status
    assert "secret" not in str(raised.value) and len(requests) == 1


@pytest.mark.parametrize(
    "data",
    [
        {"data": [{"id": None}]},
        {"data": "bad"},
        {"data": [{"id": "\n"}]},
        {"data": [], "has_more": True, "last_id": None},
    ],
)
async def test_invalid_catalog_is_rejected(data):
    with pytest.raises(DiscoveryError, match="invalid"):
        await discover_models(
            resolve_model("anthropic/test"),
            "key",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data)),
        )


async def test_discovery_bounds_and_custom_endpoint_preflight(monkeypatch):
    def unexpected(request):
        pytest.fail("Preflight must send no request")

    for config, key, kind in [
        (resolve_model("openai/test"), None, "credentials"),
        (resolve_model("custom/test"), None, "invalid"),
    ]:
        with pytest.raises(DiscoveryError) as raised:
            await discover_models(config, key, transport=httpx.MockTransport(unexpected))
        assert raised.value.kind == kind
    monkeypatch.setattr("smok.models.providers.MAX_DISCOVERY_PAGES", 2)
    counter = 0

    def pages(request):
        nonlocal counter
        counter += 1
        return httpx.Response(
            200, json={"data": [{"id": str(counter)}], "has_more": True, "last_id": str(counter)}
        )

    data = await discover_models(
        resolve_model("anthropic/test"), "key", transport=httpx.MockTransport(pages)
    )
    assert counter == 2 and data["truncated"]
    with pytest.raises(DiscoveryError, match="oversized"):
        await discover_models(
            resolve_model("local/test"),
            None,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"x" * 1001)),
            max_bytes=1000,
        )
    monkeypatch.setattr("smok.models.providers.DISCOVERY_SECONDS", 0.01)

    async def slow(request):
        await asyncio.sleep(1)

    with pytest.raises(DiscoveryError) as raised:
        await discover_models(
            resolve_model("local/test"), None, transport=httpx.MockTransport(slow)
        )
    assert raised.value.kind == "connection"


def test_responses_profile_parameters_and_frozen_legacy_override():
    config = resolve_model(
        "openai/explicit",
        overrides={"models": {"openai/explicit": {"reasoning_effort": "high", "temperature": 0.2}}},
    )
    assert config.reasoning_effort == "high" and config.temperature == 0.2
    frozen = resolve_model(
        "openai/explicit", overrides={"models": {"openai/explicit": {"adapter": "openai_compat"}}}
    )
    assert frozen.adapter == "openai_compat"
    # Explanatory profile metadata is not serialized as provider request data.
    assert "test-only" not in json.dumps(provider_catalog())
    assert not replace(resolve_model("custom/test"), base_url="https://real.invalid/v1").local
