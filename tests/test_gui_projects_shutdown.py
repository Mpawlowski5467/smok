"""Focused launch/shutdown races and degraded-registry response contracts."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from smok.gui.projects import ProjectManager, ProjectRegistry


@pytest.mark.parametrize("cancel_first_waiter", [False, True])
async def test_close_waits_for_inflight_launch_and_rejects_later_launches(
    tmp_path, monkeypatch, cancel_first_waiter
):
    started, release, terminated = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Child:
        returncode = None

        def terminate(self):
            terminated.set()

        async def wait(self):
            await terminated.wait()
            self.returncode = 0
            return self.returncode

    child = Child()

    async def handshake():
        started.set()
        await release.wait()
        return b'{"url":"http://127.0.0.1:12345/#token=test"}\n'

    child.stdout = SimpleNamespace(readline=handshake)

    async def spawn(*args, **kwargs):
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    manager = ProjectManager(registry=ProjectRegistry(tmp_path / "registry.json"))
    opening = asyncio.create_task(manager.open(tmp_path))
    await started.wait()
    closing = asyncio.create_task(manager.close())
    # close() publishes its guard before its first await.
    await asyncio.sleep(0)
    assert manager.closing
    assert not closing.done() and not terminated.is_set()
    with pytest.raises(ValueError, match="shutting down"):
        await manager.open(tmp_path)
    if cancel_first_waiter:
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing
    another_closer = asyncio.create_task(manager.close())
    release.set()
    await opening
    await another_closer
    if not cancel_first_waiter:
        await closing
    assert terminated.is_set() and child.returncode == 0
    assert manager.children == {}
    await manager.close()  # Repeated lifecycle cleanup remains safe.


async def test_registry_warning_is_exposed_at_response_top_level(tmp_path, monkeypatch):
    registry = ProjectRegistry(tmp_path / "registry.json")

    def denied(*args, **kwargs):
        raise PermissionError("internal detail")

    monkeypatch.setattr(registry, "remember", denied)
    manager = ProjectManager(tmp_path, registry=registry)
    manager.url = "http://127.0.0.1:12345/#token=test"
    result = await manager.open(tmp_path)
    assert result["warning"] == result["project"]["warning"]
    assert "could not be saved" in result["warning"]
    assert "internal detail" not in result["warning"]
    await manager.close()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", {}),
        ("last_opened", []),
        ("last_opened", "invalid-date"),
        ("goal", False),
        ("audience", None),
        ("kind", {}),
        ("stack", "x" * 201),
        ("path", "relative/path"),
        ("$version", 2),
        ("$version", True),
    ],
)
async def test_malformed_registry_fields_show_warning_without_changing_file(tmp_path, field, value):
    registry = ProjectRegistry(tmp_path / "registry.json")
    row = {"path": str(tmp_path), "name": "Project", "last_opened": "2026-11-29T00:00:00+00:00"}
    data = {"version": 1, "projects": [row]}
    if field == "$version":
        data["version"] = value
    else:
        row[field] = value
    original = json.dumps(data).encode()
    registry.path.write_bytes(original)
    with pytest.raises(ValueError, match="preserved"):
        registry.listing()
    manager = ProjectManager(registry=registry)
    view = await manager.view()
    assert view["recent"] == [] and "preserved" in view["warning"]
    assert registry.path.read_bytes() == original
    await manager.close()
