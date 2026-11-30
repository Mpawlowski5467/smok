"""Connection setup never generates, discloses keys, or overlaps workspace writers."""

import copy

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup

from smok.models.providers import DiscoveryError


class NativeFixture:
    def __init__(self):
        self.busy = False
        self.closed = False
        self.runs = {}
        self.calls = []

    async def status(self):
        self.calls.append("status")
        return {"connections": [{"id": "codex", "authenticated": True}]}

    async def models(self, provider):
        return {"provider": provider, "models": [{"id": "native-test"}]}

    async def login(self, provider):
        return {"provider": provider, "kind": "terminal", "command": "claude auth login"}

    async def start(self, provider, prompt, **options):
        assert not self.busy
        self.calls.append((provider, prompt, options))
        self.busy = True
        identifier = str(len(self.runs) + 1)
        self.runs[identifier] = {
            "id": identifier,
            "provider": provider,
            "status": "awaiting_approval",
            "cost_usd": None,
            "cost_status": "unknown",
            "approvals": [{"id": "approval"}],
        }
        return self.snapshot(identifier)

    def snapshot(self, identifier):
        return copy.deepcopy(self.runs[identifier])

    async def approve(self, identifier, approval_id, decision):
        self.calls.append((identifier, approval_id, decision))
        self.runs[identifier]["approvals"] = []
        self.runs[identifier]["status"] = "running"
        return self.snapshot(identifier)

    async def cancel(self, identifier):
        self.busy = False
        self.runs[identifier]["status"] = "cancelled"
        return self.snapshot(identifier)

    async def close(self):
        self.busy = False
        self.closed = True


@pytest.fixture
def connected(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("SMOK_API_KEY", "")
    service, app = setup(tmp_path)
    service.connections = NativeFixture()
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        yield service, client
    assert service.connections.closed


def test_provider_save_preserves_profiles_and_never_exposes_key(connected):
    service, client = connected
    service.config.update(
        {
            "profiles": {
                "local/kept": {"temperature": 0.2},
                "openai/future-model": {"max_output_tokens": 2048},
            }
        }
    )
    before = client.get("/api/connections").json()
    assert len(before["providers"]) >= 15
    response = client.post(
        "/api/connections/providers/openai/connect",
        json={
            "revision": before["settings"]["revision"],
            "model": "future-model",
            "api_key": "test-only-super-secret",
            "make_default": True,
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert not result["verified"]
    assert result["model"] == "openai/future-model"
    assert service.config.resolve("openai/future-model").max_output_tokens == 2048
    assert result["settings"]["default_model"] == "openai/future-model"
    assert result["settings"]["profiles"]["local/kept"]["temperature"] == 0.2
    saved_profile = result["settings"]["profiles"]["openai/future-model"]
    assert saved_profile["context_mode"] == "auto"
    assert {"context_limits", "context_identity"}.isdisjoint(saved_profile)
    assert service.config.saved_keys()["OPENAI_API_KEY"] == "test-only-super-secret"
    assert "test-only-super-secret" not in response.text
    refreshed = client.get("/api/connections")
    assert "test-only-super-secret" not in refreshed.text
    assert next(p for p in refreshed.json()["providers"] if p["id"] == "openai")["configured"]
    stale = client.post(
        "/api/connections/providers/openai/connect",
        json={
            "revision": before["settings"]["revision"],
            "model": "another",
        },
    )
    assert stale.status_code == 409
    assert "openai/another" not in service.config.data["profiles"]
    assert service.connections.calls == []


def test_connection_save_keeps_manual_context_choice_without_runtime_metadata(connected):
    service, client = connected
    service.config.update(
        {"profiles": {"local/manual-window": {"context_mode": "manual", "context_window": 65536}}}
    )
    response = client.post(
        "/api/connections/providers/local/connect",
        json={"revision": service.config.revision(), "model": "manual-window"},
    )
    assert response.status_code == 200, response.text
    saved = service.config.data["profiles"]["local/manual-window"]
    assert saved["context_mode"] == "manual"
    assert saved["context_window"] == 65536
    assert {"context_limits", "context_identity"}.isdisjoint(saved)


def test_discovery_is_transient_and_credential_validation_is_redacted(connected, monkeypatch):
    service, client = connected
    revision = service.config.revision()
    calls = []

    async def discover(config, key):
        calls.append((config, key))
        return {"provider": "openai", "models": [{"id": "discovered"}], "truncated": False}

    monkeypatch.setattr("smok.gui.connections.discover_models", discover)
    response = client.post(
        "/api/connections/providers/openai/models", json={"api_key": "temporary"}
    )
    assert response.status_code == 200
    assert calls[0][1] == "temporary"
    assert service.config.revision() == revision
    assert not service.config.saved_keys()
    invalid = client.post(
        "/api/connections/providers/openai/models",
        json={
            "api_key": {"nested": "never-echo-this"},
        },
    )
    assert invalid.status_code == 422
    assert "never-echo-this" not in invalid.text
    assert len(calls) == 1

    async def failure(config, key):
        raise DiscoveryError("http", "Model discovery returned HTTP 401.", status_code=401)

    monkeypatch.setattr("smok.gui.connections.discover_models", failure)
    response = client.post(
        "/api/connections/providers/openai/models", json={"api_key": "temporary"}
    )
    assert response.status_code == 409
    assert "temporary" not in response.text


def test_custom_endpoint_is_explicit_and_remote_cost_remains_unknown(connected):
    service, client = connected
    revision = service.config.revision()
    for provider, extra in [("custom", {}), ("openai", {"base_url": "https://example.org/v1"})]:
        result = client.post(
            f"/api/connections/providers/{provider}/connect",
            json={
                "revision": revision,
                "model": "test-model",
                **extra,
            },
        )
        assert result.status_code == 409
    result = client.post(
        "/api/connections/providers/custom/connect",
        json={
            "revision": revision,
            "model": "org/model",
            "base_url": "https://example.org/v1",
        },
    )
    assert result.status_code == 200, result.text
    config = service.config.resolve("custom/org/model")
    assert config.base_url == "https://example.org/v1"
    assert not config.local
    assert config.prices == {}


def test_native_run_excludes_chat_writers_and_requires_explicit_billing(connected):
    service, client = connected
    session = client.post("/api/sessions", json={}).json()
    response = client.post("/api/connections/runs", json={"provider": "codex", "prompt": "inspect"})
    assert response.status_code == 202
    identifier = response.json()["id"]
    assert service.connections.calls[-1][2] == {
        "model": None,
        "permission": "read-only",
        "seconds": 300,
        "allow_api_billing": False,
    }
    assert client.post("/api/sessions", json={}).status_code == 409
    assert client.put("/api/settings", json={"permissions": "auto-edit"}).status_code == 409
    assert (
        client.post(
            f"/api/sessions/{session['id']}/actions",
            json={
                "action": "prompt",
                "data": {"prompt": "change files"},
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/connections/runs",
            json={
                "provider": "claude-code",
                "prompt": "overlap",
            },
        ).status_code
        == 409
    )
    assert client.post("/api/connections/native/codex/login").status_code == 409
    assert client.get("/api/connections").json()["runs"][0]["id"] == identifier
    assert (
        client.post(
            f"/api/connections/runs/{identifier}/approvals",
            json={
                "approval_id": "approval",
                "decision": "accept",
            },
        ).status_code
        == 200
    )
    assert service.connections.calls[-1] == (identifier, "approval", "accept")
    assert client.post(f"/api/connections/runs/{identifier}/cancel").json()["status"] == "cancelled"
    assert client.post("/api/sessions", json={}).status_code == 200


def test_native_routes_keep_origin_and_request_guards(connected):
    service, client = connected
    assert (
        client.post(
            "/api/connections/native/status", headers={"origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/connections/runs", json={"provider": "arbitrary", "prompt": "x"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/connections/runs", json={"provider": "codex", "prompt": "x", "seconds": 99999}
        ).status_code
        == 422
    )
    assert service.connections.calls == []
    client.cookies.clear()
    assert client.get("/api/connections").status_code == 401
    assert client.post("/api/connections/native/status").status_code == 401


def test_missing_native_install_has_actionable_public_error(connected, monkeypatch):
    from smok.connections.errors import NativeConnectionError

    service, client = connected

    async def missing(provider):
        raise NativeConnectionError("Install the official Codex CLI first.")

    monkeypatch.setattr(service.connections, "models", missing)
    result = client.post("/api/connections/native/codex/models")
    assert result.status_code == 409
    assert result.json()["detail"] == "Install the official Codex CLI first."


def test_named_provider_does_not_forward_keys_to_inherited_endpoint(connected, monkeypatch):
    service, client = connected
    monkeypatch.setenv("OPENAI_BASE_URL", "https://alternate.example.invalid/v1")

    async def must_not_discover(*args):
        pytest.fail("A key must not be sent to an undisplayed endpoint")

    monkeypatch.setattr("smok.gui.connections.discover_models", must_not_discover)
    result = client.post(
        "/api/connections/providers/openai/models", json={"api_key": "private-key"}
    )
    assert result.status_code == 409
    assert "overrides" in result.json()["detail"]
    result = client.post(
        "/api/connections/providers/openai/connect",
        json={
            "revision": service.config.revision(),
            "model": "test",
            "api_key": "private-key",
        },
    )
    assert result.status_code == 409
    assert not service.config.saved_keys()


def test_endpoint_environment_override_cannot_silently_change_saved_connection(
    connected, monkeypatch
):
    service, client = connected
    monkeypatch.setenv("SMOK_BASE_URL", "http://127.0.0.1:9988/v1")
    providers = client.get("/api/connections").json()["providers"]
    assert (
        next(row for row in providers if row["id"] == "local")["base_url"]
        == "http://127.0.0.1:9988/v1"
    )
    result = client.post(
        "/api/connections/providers/local/connect",
        json={
            "revision": service.config.revision(),
            "model": "local-test",
            "base_url": "http://127.0.0.1:9999/v1",
        },
    )
    assert result.status_code == 409
    assert "override" in result.json()["detail"]
    assert not service.config.data.get("profiles")


def test_launch_endpoint_override_cannot_redirect_saved_provider(connected):
    service, client = connected
    service.config.base_url = "https://launch-override.example.invalid/v1"
    for provider, extra in [
        ("openai", {"api_key": "private-key"}),
        ("custom", {"base_url": "https://selected.example/v1"}),
    ]:
        result = client.post(
            f"/api/connections/providers/{provider}/connect",
            json={
                "revision": service.config.revision(),
                "model": "selected",
                **extra,
            },
        )
        assert result.status_code == 409
        assert "--base-url" in result.json()["detail"]
    assert not service.config.saved_keys()
