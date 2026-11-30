import asyncio

# Imported pytest fixtures intentionally share their public fixture names.
# ruff: noqa: F811
import pytest
from test_gui_connections import connected  # noqa: F401
from test_gui_credentials import backend  # noqa: F401


@pytest.fixture
def browser(monkeypatch):
    urls = []

    async def opened(url):
        urls.append(url)
        return True

    monkeypatch.setattr("smok.gui.connections.open_browser", opened)
    monkeypatch.setattr("smok.gui.authorization.open_browser", opened)
    return urls


def test_selection_opens_only_provider_owned_console(connected, browser):
    service, client = connected
    response = client.post(
        "/api/connections/providers/gemini/authorize", json={"method": "api_key"}
    )
    assert response.status_code == 200
    assert response.json()["kind"] == "api_key"
    assert browser == ["https://aistudio.google.com/apikey"]
    assert not service.config.saved_keys()
    assert (
        client.post(
            "/api/connections/providers/openai/authorize",
            json={"method": "api_key", "url": "https://evil.example"},
        ).status_code
        == 422
    )
    assert client.post("/api/connections/providers/unknown/authorize", json={}).status_code == 409
    assert (
        client.post("/api/connections/providers/local/authorize", json={}).json()["kind"] == "local"
    )
    assert len(browser) == 1
    assert (
        client.post(
            "/api/connections/providers/gemini/authorize",
            json={},
            headers={"origin": "https://evil.example"},
        ).status_code
        == 403
    )


def test_native_provider_selection_starts_and_tracks_once(connected, browser):
    service, client = connected
    calls = []
    view = {
        "id": "login-test",
        "provider": "codex",
        "status": "waiting",
        "url": "https://auth.openai.com/authorize?state=test",
        "kind": "browser",
        "message": "Sign in in your browser.",
    }

    async def start(provider):
        calls.append(provider)
        return dict(view)

    async def cancel(identifier):
        assert identifier == view["id"]
        view.update(status="cancelled", url=None)
        return dict(view)

    service.connections.login = start
    service.connections.login_status = lambda identifier: dict(view)
    service.connections.login_snapshots = lambda: [dict(view)]
    service.connections.cancel_login = cancel
    for _ in range(2):
        response = client.post("/api/connections/providers/openai/authorize", json={})
        assert response.status_code == 200
        assert response.json()["native_provider"] == "codex"
    assert calls == ["codex", "codex"]
    assert len(browser) == 1
    assert client.get("/api/connections").json()["logins"][0]["id"] == "login-test"
    assert client.get("/api/connections/logins/login-test").json()["status"] == "waiting"
    assert client.post("/api/connections/logins/login-test/open").json()["opened"]
    assert len(browser) == 2
    assert client.post("/api/connections/logins/login-test/cancel").json()["status"] == "cancelled"
    assert client.post("/api/connections/logins/login-test/open").status_code == 409


def test_openrouter_authorization_saves_only_to_os_store(connected, browser, backend):
    service, client = connected
    response = client.post("/api/connections/providers/openrouter/authorize", json={})
    assert response.status_code == 200, response.text
    identifier = response.json()["login"]["id"]
    manager = client.app.state.provider_authorization
    # Exercise the callback's storage function without spending a real user's credits.
    client.portal.call(manager.save_key, "oauth-test-secret")
    assert service.config.saved_keys()["OPENROUTER_API_KEY"] == "oauth-test-secret"
    assert service.config.key_path.read_text().strip() == "{}"
    assert "oauth-test-secret" not in client.get("/api/connections").text
    assert client.post(f"/api/connections/logins/{identifier}/cancel").status_code == 200


def test_openrouter_rejects_stale_settings_and_missing_secure_store(connected, browser, backend):
    service, client = connected
    response = client.post("/api/connections/providers/openrouter/authorize", json={})
    assert response.status_code == 200
    service.config.update({"secrets": {"OPENROUTER_API_KEY": "new-user-key"}})
    manager = client.app.state.provider_authorization
    with pytest.raises(ValueError, match="changed"):
        client.portal.call(manager.save_key, "must-not-overwrite")
    assert service.config.saved_keys()["OPENROUTER_API_KEY"] == "new-user-key"
    client.portal.call(manager.cancel, response.json()["login"]["id"])
    service.config.credentials.status = lambda: {"available": False}
    assert (
        client.post("/api/connections/providers/openrouter/authorize", json={}).status_code == 409
    )


def test_browser_opener_rejects_non_https_and_credentials():
    from smok.gui.authorization import open_browser

    for url in ["file:///tmp/private", "javascript:alert(1)", "https://user:pass@example.com"]:
        with pytest.raises(ValueError):
            asyncio.run(open_browser(url))
