"""Exercise a real loopback callback with mocked exchange and browser opening."""

import asyncio
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from smok.gui.authorization import OpenRouterAuthorization


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    async def opened(_url):
        return True

    monkeypatch.setattr("smok.gui.authorization.open_browser", opened)


async def callback(view, **query):
    auth = parse_qs(urlsplit(view["url"]).query)
    callback_url = auth["callback_url"][0]
    parameters = {"state": auth["state"][0], "code": "test-code", **query}
    async with httpx.AsyncClient(trust_env=False) as client:
        return await client.get(callback_url, params=parameters)


@pytest.mark.asyncio
async def test_pkce_callback_saves_once_and_never_returns_secret():
    saved, requests = [], []

    async def save(key):
        saved.append(key)

    def exchange(request):
        requests.append(json.loads(request.content))
        assert request.url == "https://openrouter.ai/api/v1/auth/keys"
        return httpx.Response(200, json={"key": "test-only-secret-key"})

    manager = OpenRouterAuthorization(save, transport=httpx.MockTransport(exchange))
    try:
        view = await manager.start()
        assert (await manager.start())["id"] == view["id"]
        auth = parse_qs(urlsplit(view["url"]).query)
        invalid = await callback(view, state="incorrect")
        assert invalid.status_code == 400
        assert not requests and manager.busy
        result = await callback(view)
        assert result.status_code == 200
        assert saved == ["test-only-secret-key"]
        assert requests[0]["code_challenge_method"] == "S256"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(requests[0]["code_verifier"].encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        assert auth["code_challenge"] == [challenge]
        snapshot = manager.snapshot(view["id"])
        assert snapshot["status"] == "completed" and snapshot["url"] is None
        assert "test-only-secret-key" not in json.dumps(snapshot) + result.text
        assert "test-code" not in result.text
        assert result.headers["referrer-policy"] == "no-referrer"
        assert not manager.busy
        assert manager.flows[view["id"]]["verifier"] is None
        assert (await manager.cancel(view["id"]))["status"] == "completed"
    finally:
        await manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["redirect", "invalid", "oversized", "save"])
async def test_exchange_and_storage_failures_are_redacted(failure):
    async def save(_key):
        if failure == "save":
            raise ValueError("secret backend error test-only-key")

    def exchange(_request):
        if failure == "redirect":
            return httpx.Response(302, headers={"location": "https://example.com/secret"})
        if failure == "invalid":
            return httpx.Response(200, json={"key": "bad\nkey"})
        if failure == "oversized":
            return httpx.Response(200, content=b"x" * 16001)
        return httpx.Response(200, json={"key": "test-only-key"})

    manager = OpenRouterAuthorization(save, transport=httpx.MockTransport(exchange))
    try:
        view = await manager.start()
        result = await callback(view)
        assert result.status_code == 400
        snapshot = manager.snapshot(view["id"])
        assert snapshot["status"] == "failed"
        assert "test-only-key" not in json.dumps(snapshot) + result.text
        assert not manager.busy
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_cancel_expire_and_shutdown_close_listener():
    async def save(_key):
        pytest.fail("Cancelled authorization must not save a key")

    manager = OpenRouterAuthorization(save, seconds=0.05)
    first = await manager.start()
    assert (await manager.cancel(first["id"]))["status"] == "cancelled"
    second = await manager.start()
    await asyncio.sleep(0.08)
    assert manager.snapshot(second["id"])["status"] == "timed_out"
    third = await manager.start()
    await manager.close()
    assert manager.snapshot(third["id"])["status"] == "cancelled"
    assert all(flow["server"].is_serving() is False for flow in manager.flows.values())
    with pytest.raises(ValueError, match="shutting down"):
        await manager.start()


@pytest.mark.asyncio
async def test_duplicate_callback_and_host_are_rejected():
    calls = []

    async def save(key):
        calls.append(key)

    manager = OpenRouterAuthorization(save)
    try:
        view = await manager.start()
        auth = parse_qs(urlsplit(view["url"]).query)
        url = auth["callback_url"][0]
        params = urlencode({"state": auth["state"][0], "code": "first"}) + "&code=second"
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(url + "?" + params)).status_code == 400
            assert (await client.get(url, headers={"Host": "evil.example"})).status_code == 400
        assert not calls and manager.busy
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_provider_denial_without_state_matches_only_random_callback_path():
    async def save(_key):
        pytest.fail("Denied sign-in cannot save a key")

    manager = OpenRouterAuthorization(save)
    try:
        view = await manager.start()
        auth = parse_qs(urlsplit(view["url"]).query)
        callback_url = auth["callback_url"][0]
        parsed = urlsplit(callback_url)
        async with httpx.AsyncClient(trust_env=False) as client:
            invalid = await client.get(f"http://{parsed.netloc}/callback/guessed?error=denied")
            assert invalid.status_code == 400 and manager.busy
            response = await client.get(callback_url, params={"error": "access_denied"})
        assert response.status_code == 200
        assert manager.snapshot(view["id"])["status"] == "cancelled"
    finally:
        await manager.close()
