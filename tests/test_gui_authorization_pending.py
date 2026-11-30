"""OpenRouter sign-in that finishes during a chat action still stores its key."""

# Imported pytest fixtures intentionally share their public fixture names.
# ruff: noqa: F811
import asyncio
import contextlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_gui_authorization import browser  # noqa: F401
from test_gui_connections import connected  # noqa: F401
from test_gui_credentials import backend  # noqa: F401

from smok.gui.authorization import SaveDeferred
from smok.settings import ProjectSettings

KEY = "oauth-test-secret"
RULE = {"tool": "run_shell", "command": "pytest", "match": "exact"}


def authorize(client):
    response = client.post("/api/connections/providers/openrouter/authorize", json={})
    assert response.status_code == 200, response.text
    return response.json()


def hold_action(client, service):
    """Keep one chat session busy, as a running turn does. Returns its release."""
    session = service.sessions[client.post("/api/sessions", json={}).json()["id"]]

    async def start():
        session.task = asyncio.ensure_future(asyncio.Event().wait())

    async def finish():
        task, session.task = session.task, None
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    client.portal.call(start)
    return lambda: client.portal.call(finish)


def test_sign_in_finished_during_a_chat_action_saves_its_key_once_idle(connected, browser, backend):
    service, client = connected
    started = authorize(client)
    identifier = started["login"]["id"]
    manager = client.app.state.provider_authorization
    manager.retry_seconds = 0.02

    async def exchange(_code, _verifier):  # No provider request, no real credits.
        return KEY

    manager._exchange = exchange
    release = hold_action(client, service)
    # The provider sends the browser back to the loopback listener mid-action.
    query = parse_qs(urlsplit(started["url"]).query)
    page = httpx.get(
        query["callback_url"][0],
        params={"state": query["state"][0], "code": "test-code"},
        trust_env=False,
    )
    assert page.status_code == 200 and "saved once" in page.text
    view = client.get(f"/api/connections/logins/{identifier}").json()
    assert view["status"] == "waiting" and view["pending_save"] is True
    assert "saved as soon as the current action finishes" in view["message"]
    assert view["url"] is None and view["authenticated"] is False
    # The running action may remember an approval; that must not cost the user the key.
    ProjectSettings(service.root).add_rule(RULE)
    time.sleep(0.15)
    assert client.get(f"/api/connections/logins/{identifier}").json()["status"] == "waiting"
    assert "OPENROUTER_API_KEY" not in service.config.saved_keys()
    release()
    deadline = time.monotonic() + 8
    while client.get(f"/api/connections/logins/{identifier}").json()["status"] == "waiting":
        assert time.monotonic() < deadline, "The held key was not saved after Smok became idle."
        time.sleep(0.02)
    view = client.get(f"/api/connections/logins/{identifier}").json()
    assert view["status"] == "completed" and view["authenticated"], view
    assert view["pending_save"] is False
    assert service.config.saved_keys()["OPENROUTER_API_KEY"] == KEY
    assert service.config.key_path.read_text().strip() == "{}"
    assert RULE in ProjectSettings(service.root).rules
    listing = client.get("/api/connections")
    assert KEY not in listing.text + page.text + str(view)
    assert next(row for row in listing.json()["providers"] if row["id"] == "openrouter")[
        "configured"
    ]


def test_held_key_never_overwrites_a_credential_edit(connected, browser, backend):
    service, client = connected
    identifier = authorize(client)["login"]["id"]
    manager = client.app.state.provider_authorization
    release = hold_action(client, service)
    for _ in range(2):  # The first attempt and the cheap periodic retry both wait.
        with pytest.raises(SaveDeferred):
            client.portal.call(manager.save_key, KEY)
    assert not service.config.saved_keys()
    service.config.update({"secrets": {"OPENROUTER_API_KEY": "new-user-key"}})
    release()
    with pytest.raises(ValueError, match="changed"):
        client.portal.call(manager.save_key, KEY)
    assert service.config.saved_keys()["OPENROUTER_API_KEY"] == "new-user-key"
    client.portal.call(manager.cancel, identifier)


def test_settings_update_in_progress_also_holds_the_key(connected, browser, backend):
    service, client = connected
    identifier = authorize(client)["login"]["id"]
    manager = client.app.state.provider_authorization
    service.updating = True
    with pytest.raises(SaveDeferred):
        client.portal.call(manager.save_key, KEY)
    service.updating = False
    client.portal.call(manager.save_key, KEY)
    assert service.config.saved_keys()["OPENROUTER_API_KEY"] == KEY
    client.portal.call(manager.cancel, identifier)


@pytest.mark.parametrize("edit", ["project", "credentials"])
def test_change_before_the_browser_returns_is_judged_by_what_changed(
    connected, browser, backend, edit
):
    service, client = connected
    identifier = authorize(client)["login"]["id"]
    manager = client.app.state.provider_authorization
    release = hold_action(client, service)
    if edit == "project":  # Written by the running action itself: the key just waits.
        ProjectSettings(service.root).add_rule(RULE)
        with pytest.raises(SaveDeferred):
            client.portal.call(manager.save_key, KEY)
        release()
        client.portal.call(manager.save_key, KEY)
        assert service.config.saved_keys()["OPENROUTER_API_KEY"] == KEY
    else:  # A key edited elsewhere is never overwritten, busy or not.
        service.config.update({"secrets": {"OPENROUTER_API_KEY": "new-user-key"}})
        with pytest.raises(ValueError, match="changed"):
            client.portal.call(manager.save_key, KEY)
        release()
        assert service.config.saved_keys()["OPENROUTER_API_KEY"] == "new-user-key"
    client.portal.call(manager.cancel, identifier)


def test_first_save_keeps_the_strict_settings_guard_when_smok_is_idle(connected, browser, backend):
    service, client = connected
    identifier = authorize(client)["login"]["id"]
    manager = client.app.state.provider_authorization
    ProjectSettings(service.root).add_rule(RULE)
    with pytest.raises(ValueError, match="changed"):
        client.portal.call(manager.save_key, KEY)
    assert not service.config.saved_keys()
    client.portal.call(manager.cancel, identifier)
