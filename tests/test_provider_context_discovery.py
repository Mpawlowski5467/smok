"""Native metadata enriches listed choices without changing the discovery route."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from smok.models.profiles import resolve_model
from smok.models.providers import discover_models


def catalog(*identifiers):
    return {"data": [{"id": identifier} for identifier in identifiers]}


async def test_gemini_native_metadata_pages_match_exact_ids_only():
    requests = []

    def handle(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "generativelanguage.googleapis.com"
        assert "secret-key" not in str(request.url)
        if request.url.path == "/v1beta/openai/models":
            assert request.headers["authorization"] == "Bearer secret-key"
            return httpx.Response(
                200, json=catalog("gemini-exact", "models/gemini-prefixed", "gemini-alias")
            )
        assert request.url.path == "/v1beta/models"
        assert request.headers["x-goog-api-key"] == "secret-key"
        assert "authorization" not in request.headers
        assert request.url.params["pageSize"] == "1000"
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-exact",
                            "inputTokenLimit": 1_048_576,
                            "outputTokenLimit": 65_536,
                        },
                        {
                            "name": "models/other-version",
                            "baseModelId": "gemini-alias",
                            "inputTokenLimit": 999_999,
                        },
                    ],
                    "nextPageToken": "next-page",
                },
            )
        assert request.url.params["pageToken"] == "next-page"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/gemini-prefixed", "inputTokenLimit": 262_144},
                    {"name": "models/unlisted-model", "inputTokenLimit": 200_000},
                ]
            },
        )

    result = await discover_models(
        resolve_model("gemini/gemini-exact"),
        "secret-key",
        transport=httpx.MockTransport(handle),
    )
    assert len(requests) == 3
    rows = {row["id"]: row for row in result["models"]}
    assert set(rows) == {"gemini-exact", "models/gemini-prefixed", "gemini-alias"}
    limits = rows["gemini-exact"]["context_limits"]
    assert limits["model_max_tokens"] == 1_048_576
    assert limits["max_output_tokens"] == 65_536
    assert limits["runtime_context_tokens"] is None
    assert limits["model_max_source"] == "Gemini /v1beta/models: inputTokenLimit"
    assert rows["models/gemini-prefixed"]["context_limits"]["model_max_tokens"] == 262_144
    assert "context_limits" not in rows["gemini-alias"]


@pytest.mark.parametrize(
    "selector,url",
    [
        ("gemini/model", "https://proxy.invalid/v1beta/openai"),
        ("gemini/model", "http://generativelanguage.googleapis.com/v1beta/openai"),
        ("gemini/model", "https://generativelanguage.googleapis.com:444/v1beta/openai"),
        ("gemini/model", "https://generativelanguage.googleapis.com/proxy/v1beta/openai"),
        ("local/model", "http://192.168.1.10:1234/v1"),
        ("custom/model", "http://127.0.0.1:1234/v1"),
        ("openai/gpt-6", "https://api.openai.com/v1"),
    ],
)
async def test_native_metadata_does_not_probe_other_origins_or_routes(selector, url):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=catalog("model"))

    result = await discover_models(
        replace(resolve_model(selector), base_url=url),
        "secret-key",
        transport=httpx.MockTransport(handle),
    )
    assert len(requests) == 1
    assert "context_limits" not in result["models"][0]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        httpx.Response(302, headers={"location": "https://other.invalid/models"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"models": "bad"}),
    ],
)
async def test_optional_gemini_metadata_failure_keeps_compatible_catalog(response):
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/v1beta/openai/models":
            return httpx.Response(200, json=catalog("model"))
        return response

    result = await discover_models(
        resolve_model("gemini/model"), "secret-key", transport=httpx.MockTransport(handle)
    )
    assert result["models"] == [{"id": "model", "selector": "gemini/model"}]
    assert len(requests) == 2
    assert all(request.url.host == "generativelanguage.googleapis.com" for request in requests)


async def test_optional_native_metadata_has_a_short_timeout_and_keeps_catalog(monkeypatch):
    monkeypatch.setattr("smok.models.providers.CONTEXT_DISCOVERY_SECONDS", 0.01)
    requests = []

    async def handle(request):
        requests.append(request)
        if request.url.path == "/v1beta/openai/models":
            return httpx.Response(200, json=catalog("model"))
        await asyncio.sleep(1)
        raise AssertionError("The optional metadata request must be cancelled")

    result = await discover_models(
        resolve_model("gemini/model"), "secret-key", transport=httpx.MockTransport(handle)
    )
    assert result["models"] == [{"id": "model", "selector": "gemini/model"}]
    assert len(requests) == 2


async def test_optional_metadata_shares_original_byte_budget():
    base = httpx.Response(200, json=catalog("model"))
    native = httpx.Response(
        200, json={"models": [{"name": "models/model", "inputTokenLimit": 200_000}]}
    )
    # Each response fits separately, but their combined bytes exceed the cap.
    cap = max(len(base.content), len(native.content))
    requests = []

    def handle(request):
        requests.append(request)
        return base if request.url.path == "/v1beta/openai/models" else native

    result = await discover_models(
        resolve_model("gemini/model"),
        "key",
        transport=httpx.MockTransport(handle),
        max_bytes=cap,
    )
    assert len(requests) == 2
    assert "context_limits" not in result["models"][0]


async def test_gemini_repeated_cursor_is_bounded_and_conflicting_rows_are_unknown():
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/v1beta/openai/models":
            return httpx.Response(200, json=catalog("conflict", "reliable"))
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/conflict", "inputTokenLimit": 100_000 * len(requests)},
                    {"name": "models/reliable", "inputTokenLimit": 200_000},
                ],
                "nextPageToken": "repeating-token",
            },
        )

    result = await discover_models(
        resolve_model("gemini/conflict"), "key", transport=httpx.MockTransport(handle)
    )
    assert len(requests) == 3
    assert "context_limits" not in result["models"][0]
    assert result["models"][1]["context_limits"]["model_max_tokens"] == 200_000


async def test_gemini_unique_pagination_is_bounded(monkeypatch):
    monkeypatch.setattr("smok.models.providers.MAX_DISCOVERY_PAGES", 2)
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/v1beta/openai/models":
            return httpx.Response(200, json=catalog("model"))
        return httpx.Response(
            200,
            json={
                "models": [{"name": "models/model", "inputTokenLimit": 200_000}],
                "nextPageToken": str(len(requests)),
            },
        )

    result = await discover_models(
        resolve_model("gemini/model"), "key", transport=httpx.MockTransport(handle)
    )
    assert len(requests) == 3
    assert result["models"][0]["context_limits"]["model_max_tokens"] == 200_000


async def test_lm_studio_native_maximum_and_loaded_allocation_are_distinct():
    requests = []

    def handle(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "127.0.0.1"
        assert request.headers["authorization"] == "Bearer local-test-key"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=catalog("model-key", "loaded-alias", "other-key"))
        assert request.url.path == "/api/v1/models"
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "key": "model-key",
                        "max_context_length": 262_144,
                        "loaded_instances": [
                            {"id": "model-key", "config": {"context_length": 8192}},
                            {"id": "loaded-alias", "config": {"context_length": 32_768}},
                        ],
                    },
                    {
                        "key": "other-key",
                        "max_context_length": 131_072,
                        "loaded_instances": [
                            {"id": "unlisted-alias", "config": {"context_length": 4096}}
                        ],
                    },
                    {"key": "unlisted-model", "max_context_length": 200_000},
                ]
            },
        )

    result = await discover_models(
        resolve_model("local/model-key"),
        "local-test-key",
        transport=httpx.MockTransport(handle),
    )
    assert len(requests) == 2
    rows = {row["id"]: row["context_limits"] for row in result["models"]}
    assert set(rows) == {"model-key", "loaded-alias", "other-key"}
    assert rows["model-key"]["model_max_tokens"] == 262_144
    assert rows["model-key"]["runtime_context_tokens"] == 8192
    assert rows["loaded-alias"]["model_max_tokens"] == 262_144
    assert rows["loaded-alias"]["runtime_context_tokens"] == 32_768
    assert rows["other-key"]["model_max_tokens"] == 131_072
    assert rows["other-key"]["runtime_context_tokens"] is None


async def test_lm_studio_conflicting_loaded_instances_are_not_treated_as_reliable():
    def handle(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=catalog("model"))
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "key": "model",
                        "max_context_length": 131_072,
                        "loaded_instances": [
                            {"id": "model", "config": {"context_length": 4096}},
                            {"id": "model", "config": {"context_length": 32_768}},
                        ],
                    }
                ]
            },
        )

    result = await discover_models(
        resolve_model("local/model"), None, transport=httpx.MockTransport(handle)
    )
    assert "context_limits" not in result["models"][0]


@pytest.mark.parametrize("status", [404, 405, 501])
async def test_lm_studio_legacy_metadata_fallback_retains_path_prefix(status):
    paths = []

    def handle(request):
        paths.append(request.url.path)
        assert request.url.params["route"] == "test"
        if request.url.path == "/prefix/v1/models":
            return httpx.Response(200, json=catalog("model"))
        if request.url.path == "/prefix/api/v1/models":
            return httpx.Response(status)
        assert request.url.path == "/prefix/api/v0/models"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "model", "max_context_length": 65_536, "loaded_context_length": 8192}
                ]
            },
        )

    config = replace(
        resolve_model("local/model"), base_url="http://[::1]:1234/prefix/v1?route=test"
    )
    result = await discover_models(config, None, transport=httpx.MockTransport(handle))
    assert len(paths) == 3
    limits = result["models"][0]["context_limits"]
    assert limits["model_max_tokens"] == 65_536
    assert limits["runtime_context_tokens"] == 8192


@pytest.mark.parametrize("status", [200, 302, 401, 500])
async def test_lm_studio_does_not_fallback_on_malformed_or_other_failure(status):
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=catalog("model"))
        assert request.url.path == "/api/v1/models"
        return httpx.Response(
            status, content=b"bad", headers={"location": "http://external.invalid/models"}
        )

    result = await discover_models(
        resolve_model("local/model"), None, transport=httpx.MockTransport(handle)
    )
    assert len(requests) == 2
    assert result["models"] == [{"id": "model", "selector": "local/model"}]


async def test_reported_compatible_capacity_wins_over_supplemental_metadata():
    def handle(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "model", "context_length": 8192}]})
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "key": "model",
                        "max_context_length": 131_072,
                        "loaded_instances": [{"id": "model", "config": {"context_length": 4096}}],
                    }
                ]
            },
        )

    result = await discover_models(
        resolve_model("local/model"), None, transport=httpx.MockTransport(handle)
    )
    limits = result["models"][0]["context_limits"]
    assert limits["model_max_tokens"] == 8192
    assert limits["model_max_source"] == "Model endpoint: context_length"
    assert limits["runtime_context_tokens"] == 4096
