"""A key OpenRouter already created is held in memory until Smok can store it."""

import asyncio
import json

import httpx
import pytest
from test_provider_authorization import callback

from smok.gui.authorization import SAVE_PENDING, OpenRouterAuthorization, SaveDeferred

KEY = "test-only-secret-key"


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    async def opened(_url):
        return True

    monkeypatch.setattr("smok.gui.authorization.open_browser", opened)


class Storage:
    """Stands in for Smok's settings: busy until released, then one outcome."""

    def __init__(self, *, failure=None):
        self.busy, self.failure = True, failure
        self.attempts, self.saved = 0, []

    async def save(self, key):
        self.attempts += 1
        if self.busy:
            raise SaveDeferred
        if self.failure is not None:
            raise self.failure
        self.saved.append(key)


def manager_for(storage, **options):
    exchanges = []

    def exchange(request):
        exchanges.append(json.loads(request.content))
        return httpx.Response(200, json={"key": KEY})

    options.setdefault("retry_seconds", 0.01)
    manager = OpenRouterAuthorization(
        storage.save, transport=httpx.MockTransport(exchange), **options
    )
    return manager, exchanges


async def settled(manager, identifier):
    async with asyncio.timeout(5):
        while manager.snapshot(identifier)["status"] == "waiting":  # noqa: ASYNC110
            await asyncio.sleep(0.005)
    return manager.snapshot(identifier)


def public(manager, *responses):
    return json.dumps(manager.snapshots()) + "".join(response.text for response in responses)


async def test_key_created_while_busy_is_kept_and_saved_once_idle():
    storage = Storage()
    # The browser window expires long before Smok becomes idle in this test.
    manager, exchanges = manager_for(storage, seconds=0.05)
    try:
        view = await manager.start()
        result = await callback(view)
        assert result.status_code == 200 and "saved once" in result.text
        snapshot = manager.snapshot(view["id"])
        assert snapshot["status"] == "waiting" and snapshot["pending_save"] is True
        assert snapshot["message"] == SAVE_PENDING and snapshot["url"] is None
        assert snapshot["authenticated"] is False and snapshot["error"] is None
        flow = manager.flows[view["id"]]
        assert flow["key"] == KEY and flow["verifier"] is None and flow["state"] is None
        assert not flow["server"].is_serving()
        # Selecting the provider again reuses this attempt instead of creating another key.
        again = await manager.start()
        assert again["id"] == view["id"] and again["reused"] and manager.busy
        with pytest.raises(ValueError, match="new sign-in"):
            await manager.reopen(view["id"])
        await asyncio.sleep(0.12)
        assert manager.snapshot(view["id"])["status"] == "waiting"
        assert storage.attempts > 2 and storage.saved == []
        storage.busy = False
        snapshot = await settled(manager, view["id"])
        assert snapshot["status"] == "completed" and snapshot["authenticated"] is True
        assert snapshot["pending_save"] is False and not manager.busy
        assert storage.saved == [KEY] and len(exchanges) == 1
        assert flow["key"] is None
        assert KEY not in public(manager, result) and "test-code" not in public(manager, result)
        attempts = storage.attempts
        await asyncio.sleep(0.05)
        assert storage.attempts == attempts
    finally:
        await manager.close()


async def test_waiting_for_idle_is_bounded_and_names_the_unused_key():
    storage = Storage()
    manager, _ = manager_for(storage, save_seconds=0.05)
    try:
        view = await manager.start()
        result = await callback(view)
        snapshot = await settled(manager, view["id"])
        assert snapshot["status"] == "failed" and snapshot["pending_save"] is False
        assert "stayed busy" in snapshot["error"] and "unused key" in snapshot["error"]
        assert storage.attempts >= 2 and storage.saved == []
        assert manager.flows[view["id"]]["key"] is None
        assert KEY not in public(manager, result)
    finally:
        await manager.close()


async def test_storage_failure_after_waiting_is_redacted():
    storage = Storage(failure=ValueError(f"secret backend error {KEY}"))
    manager, _ = manager_for(storage)
    try:
        view = await manager.start()
        result = await callback(view)
        assert manager.snapshot(view["id"])["pending_save"] is True
        storage.busy = False
        snapshot = await settled(manager, view["id"])
        assert snapshot["status"] == "failed" and "unused keys" in snapshot["error"]
        assert manager.flows[view["id"]]["key"] is None
        assert KEY not in public(manager, result)
    finally:
        await manager.close()


@pytest.mark.parametrize("ending", ["cancel", "close"])
async def test_cancel_and_shutdown_drop_the_held_key(ending):
    storage = Storage()
    manager, _ = manager_for(storage)
    try:
        view = await manager.start()
        await callback(view)
        assert manager.flows[view["id"]]["key"] == KEY
        if ending == "cancel":
            await manager.cancel(view["id"])
        else:
            await manager.close()
        snapshot = manager.snapshot(view["id"])
        assert snapshot["status"] == "cancelled" and "unused key" in snapshot["message"]
        assert manager.flows[view["id"]]["key"] is None and not manager.busy
        storage.busy = False
        attempts = storage.attempts
        await asyncio.sleep(0.05)
        assert storage.attempts == attempts and storage.saved == []
        assert KEY not in public(manager)
    finally:
        await manager.close()


async def test_interrupted_callback_does_not_discard_a_created_key():
    storing, saved = asyncio.Event(), []

    async def save(key):
        if not storing.is_set():
            storing.set()
            await asyncio.Event().wait()  # The first attempt outlives the callback's limit.
        saved.append(key)

    manager = OpenRouterAuthorization(
        save,
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"key": KEY})),
        retry_seconds=0.01,
    )
    try:
        view = await manager.start()
        request = asyncio.create_task(callback(view))
        await storing.wait()
        for handler in tuple(manager.flows[view["id"]]["handlers"]):
            handler.cancel()
        result = await request
        assert result.status_code == 200 and "saved once" in result.text
        snapshot = await settled(manager, view["id"])
        assert snapshot["status"] == "completed" and saved == [KEY]
        assert KEY not in public(manager, result)
    finally:
        await manager.close()
