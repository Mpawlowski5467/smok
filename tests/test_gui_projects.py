"""Project lifecycle stays outside repositories and preserves independent servers."""

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from smok.gui.projects import ProjectManager, ProjectRegistry, create_hub_app, data_directory
from smok.gui.server import create_app


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(tmp_path / "private-state" / "projects.json")


def test_guided_creation_writes_only_new_folder_and_brief(tmp_path, registry):
    project = registry.create(
        name="Weather journal",
        parent=tmp_path,
        goal="Track forecasts",
        audience="Walkers",
        kind="Web app",
        stack="TypeScript",
    )
    root = Path(project["path"])
    assert list(root.iterdir()) == [root / "PROJECT.md"]
    brief = (root / "PROJECT.md").read_text()
    assert "Track forecasts" in brief and "Walkers" in brief and "TypeScript" in brief
    assert registry.listing()[0]["path"] == str(root)
    with pytest.raises(ValueError, match="already exists"):
        registry.create(name="Weather journal", parent=tmp_path)
    assert (root / "PROJECT.md").read_text() == brief


@pytest.mark.parametrize(
    "name", ["../escape", "a/b", "a\\b", ".hidden", "..", "CON", "bad:name", "new\nfolder"]
)
def test_project_names_cannot_escape_or_use_reserved_paths(tmp_path, registry, name):
    with pytest.raises(ValueError):
        registry.create(name=name, parent=tmp_path)
    assert not registry.path.exists()


def test_registry_deduplicates_canonical_paths_and_retains_missing_projects(tmp_path, registry):
    root = tmp_path / "project"
    root.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    registry.remember(root, goal="Keep metadata")
    registry.remember(alias)
    assert len(registry.listing()) == 1
    assert registry.listing()[0]["goal"] == "Keep metadata"
    alias.unlink()
    root.rmdir()
    assert registry.listing()[0]["exists"] is False
    registry.forget(root)
    assert registry.listing() == []


def test_concurrent_registry_writers_keep_every_project(tmp_path, registry):
    folders = [tmp_path / f"project-{index}" for index in range(12)]
    for root in folders:
        root.mkdir()
    with ThreadPoolExecutor(max_workers=6) as executor:
        list(executor.map(lambda root: ProjectRegistry(registry.path).remember(root), folders))
    assert {row["path"] for row in registry.listing()} == {str(root) for root in folders}


async def test_corrupt_registry_is_preserved_and_hub_can_still_show(tmp_path, registry):
    registry.path.parent.mkdir()
    registry.path.write_text("broken data")
    manager = ProjectManager(registry=registry)
    view = await manager.view()
    assert view["recent"] == [] and "preserved" in view["warning"]
    project = registry.create(name="Recoverable", parent=tmp_path)
    assert "warning" in project
    assert (Path(project["path"]) / "PROJECT.md").is_file()
    assert registry.path.read_text() == "broken data"


def test_registry_does_not_follow_redirected_file(tmp_path, registry):
    registry.path.parent.mkdir()
    protected = tmp_path / "protected.json"
    protected.write_text("untouched")
    registry.path.symlink_to(protected)
    with pytest.raises(ValueError, match="symbolic"):
        registry.remember(tmp_path)
    assert protected.read_text() == "untouched"


def test_registry_environment_override_stays_outside_project(tmp_path, monkeypatch):
    monkeypatch.setenv("SMOK_PROJECTS_DATA", str(tmp_path / "application-state"))
    assert data_directory() == tmp_path / "application-state"


class DesktopFixture:
    def __init__(self, *, fail=False):
        self.calls = []
        self.fail = fail

    async def request(self, action, **data):
        self.calls.append((action, data))
        if self.fail:
            raise ValueError("Host startup failed")
        return {"path": None} if action == "choose_directory" else {"opened": True}


@pytest.fixture
def hub(registry):
    bridge = DesktopFixture()
    manager = ProjectManager(registry=registry, native_host=bridge)
    app = create_hub_app(token="test-secret", origin="http://127.0.0.1:8765", manager=manager)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers["origin"] = "http://127.0.0.1:8765"
        yield client, manager, bridge


def login(client):
    assert client.post("/api/login", json={"token": "test-secret"}).status_code == 200


def test_hub_requires_own_origin_and_token_before_host_actions(hub, tmp_path):
    client, manager, bridge = hub
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/projects/open", json={"path": str(tmp_path)}).status_code == 401
    login(client)
    assert (
        client.post(
            "/api/projects/open",
            json={"path": str(tmp_path)},
            headers={"origin": "https://evil.example"},
        ).status_code
        == 403
    )
    assert client.get("/api/projects", headers={"host": "evil.example"}).status_code == 403
    assert not bridge.calls
    bootstrap = client.get("/api/bootstrap").json()
    assert bootstrap["mode"] == "projects" and bootstrap["workspace"] is None
    assert not hasattr(client.app.state, "service")
    assert client.get("/api/sessions").status_code == 404


def test_hub_native_open_create_choose_and_forget(hub, tmp_path):
    client, manager, bridge = hub
    login(client)
    response = client.post(
        "/api/projects/create",
        json={"name": "New app", "parent": str(tmp_path), "goal": "A useful app"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["opened"] == "current" and "url" not in result
    assert bridge.calls == [("open_project", {"workspace": str(tmp_path / "New app")})]
    assert client.post("/api/projects/choose-folder", json={"purpose": "parent"}).json() == {
        "path": None
    }
    assert client.get("/api/projects").json()["recent"][0]["goal"] == "A useful app"
    client.post("/api/projects/forget", json={"path": result["project"]["path"]})
    assert manager.registry.listing() == []
    assert (tmp_path / "New app" / "PROJECT.md").is_file()


def test_successful_create_is_recoverable_when_project_open_fails(hub, tmp_path):
    client, manager, bridge = hub
    login(client)
    bridge.fail = True
    result = client.post(
        "/api/projects/create", json={"name": "Preserved", "parent": str(tmp_path)}
    ).json()
    assert result["opened"] == "none" and result["error"]
    assert Path(result["project"]["path"]).is_dir()
    assert manager.registry.listing()[0]["name"] == "Preserved"


def test_workspace_project_routes_report_permission_errors(tmp_path, registry, monkeypatch):
    manager = ProjectManager(tmp_path, registry=registry)

    def denied(**kwargs):
        raise PermissionError("private internal detail")

    monkeypatch.setattr(registry, "create", denied)
    app = create_app(tmp_path, token="test-secret", project_manager=manager)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers["origin"] = "http://127.0.0.1:8765"
        login(client)
        response = client.post(
            "/api/projects/create", json={"name": "Restricted", "parent": str(tmp_path)}
        )
        assert response.status_code == 409
        assert "permission" in response.json()["detail"]
        assert "private internal" not in response.text


async def test_browser_projects_use_independent_servers_dedupe_and_cleanup(
    tmp_path, registry, monkeypatch
):
    # Real local subprocesses and HTTP authentication; no generation or host credentials.
    monkeypatch.setenv("SMOK_PROJECTS_DATA", str(registry.path.parent))
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    manager = ProjectManager(registry=registry)
    children = []
    try:
        results = await asyncio.gather(manager.open(first), manager.open(second))
        assert all(result["opened"] == "current" for result in results)
        assert results[0]["url"] != results[1]["url"]
        children = [child for child, _ in manager.children.values()]
        for root, result in zip((first, second), results, strict=True):
            parsed = urlparse(result["url"])
            origin = f"{parsed.scheme}://{parsed.netloc}"
            async with httpx.AsyncClient(base_url=origin, headers={"origin": origin}) as client:
                assert (await client.get("/api/bootstrap")).status_code == 401
                assert (
                    await client.post(
                        "/api/login", json={"token": parsed.fragment.removeprefix("token=")}
                    )
                ).status_code == 200
                bootstrap = (await client.get("/api/bootstrap")).json()
                assert bootstrap["workspace"] == str(root)
                assert bootstrap["mode"] == "workspace"
        again = await manager.open(first)
        assert again["url"] == results[0]["url"]
        assert len(manager.children) == 2
    finally:
        await manager.close()
    assert children and all(child.returncode is not None for child in children)
    assert manager.children == {}


async def test_browser_child_inherits_explicit_configuration(tmp_path, registry, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = tmp_path / "settings.yaml"
    commands = []

    async def spawn(*command, **kwargs):
        commands.append(command)

        async def read():
            return b'{"url":"http://127.0.0.1:12345/#token=test"}\n'

        return SimpleNamespace(stdout=SimpleNamespace(readline=read), returncode=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    manager = ProjectManager(
        registry=registry,
        model="ollama/example",
        config=config,
        base_url="http://127.0.0.1:11434/v1",
    )
    await manager.open(root)
    command = commands[0]
    for flag, value in [
        ("--model", "ollama/example"),
        ("--config", str(config)),
        ("--base-url", "http://127.0.0.1:11434/v1"),
    ]:
        assert command[command.index(flag) + 1] == value


async def test_no_workspace_launcher_starts_hub_and_roundtrips_native_chooser(tmp_path):
    environment = {**os.environ, "SMOK_PROJECTS_DATA": str(tmp_path / "application-state")}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "smok.gui.launcher",
        "--native",
        "--port",
        "0",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=environment,
    )
    try:
        handshake = json.loads(await asyncio.wait_for(process.stdout.readline(), 15))
        parsed = urlparse(handshake["url"])
        origin = f"{parsed.scheme}://{parsed.netloc}"
        async with httpx.AsyncClient(base_url=origin, headers={"origin": origin}) as client:
            await client.post("/api/login", json={"token": parsed.fragment.removeprefix("token=")})
            bootstrap = (await client.get("/api/bootstrap")).json()
            assert bootstrap["mode"] == "projects" and bootstrap["workspace"] is None
            assert bootstrap["projects"]["host"] == "desktop"
            assert not (tmp_path / ".smok").exists()
            request = asyncio.create_task(
                client.post("/api/projects/choose-folder", json={"purpose": "parent"})
            )
            event = json.loads(await asyncio.wait_for(process.stdout.readline(), 5))
            assert event["event"] == "choose_directory" and event["purpose"] == "parent"
            process.stdin.write(
                (json.dumps({"id": event["id"], "result": {"path": str(tmp_path)}}) + "\n").encode()
            )
            await process.stdin.drain()
            response = await request
            assert response.status_code == 200 and response.json() == {"path": str(tmp_path)}
    finally:
        process.terminate()
        await asyncio.wait_for(process.wait(), 20)


@pytest.mark.parametrize("start_in_workspace", [False, True])
async def test_browser_navigation_reuses_originating_launcher_and_live_projects(
    tmp_path, start_in_workspace
):
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    environment = {**os.environ, "SMOK_PROJECTS_DATA": str(tmp_path / "application-state")}
    command = [
        sys.executable,
        "-m",
        "smok.gui.launcher",
        "--no-browser",
        "--handshake-only",
        "--port",
        "0",
    ]
    if start_in_workspace:
        command += ["--workspace", str(first)]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        env=environment,
    )
    origins = set()

    async def connect(url):
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        origins.add(origin)
        client = httpx.AsyncClient(base_url=origin, headers={"origin": origin})
        assert (await client.get("/api/bootstrap")).status_code == 401
        assert (
            await client.post("/api/login", json={"token": parsed.fragment.removeprefix("token=")})
        ).status_code == 200
        return client

    clients = []
    try:
        entry_url = json.loads(await asyncio.wait_for(process.stdout.readline(), 15))["url"]
        entry = await connect(entry_url)
        clients.append(entry)
        opened_first = (await entry.post("/api/projects/open", json={"path": str(first)})).json()
        assert opened_first["opened"] == "current"
        if start_in_workspace:
            assert opened_first["url"] == entry_url
        first_client = await connect(opened_first["url"])
        clients.append(first_client)
        opened_second = (
            await first_client.post("/api/projects/open", json={"path": str(second)})
        ).json()
        assert opened_second["opened"] == "current"
        assert opened_second["url"] != opened_first["url"]
        second_client = await connect(opened_second["url"])
        clients.append(second_client)
        # This is the cross-origin A -> B -> A path, not two opens from the hub.
        back_to_first = (
            await second_client.post("/api/projects/open", json={"path": str(first)})
        ).json()
        assert back_to_first["url"] == opened_first["url"]
        back_to_second = (
            await first_client.post("/api/projects/open", json={"path": str(second)})
        ).json()
        assert back_to_second["url"] == opened_second["url"]
        assert (await second_client.get("/api/bootstrap")).json()["workspace"] == str(second)
        # No coordinator launch token is persisted in the global recent list.
        registry_text = (tmp_path / "application-state" / "projects.json").read_text()
        assert "token=" not in registry_text and "127.0.0.1" not in registry_text
    finally:
        for client in clients:
            await client.aclose()
        process.terminate()
        await asyncio.wait_for(process.wait(), 25)
    # The original launcher still owns and closes every project after navigation.
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        for origin in origins:
            with pytest.raises(httpx.ConnectError):
                await client.get(origin + "/api/health")


async def test_unavailable_browser_coordinator_does_not_start_duplicate(tmp_path, monkeypatch):
    manager = ProjectManager(coordinator="http://127.0.0.1:12345/#token=private")

    async def unavailable(*args, **kwargs):
        raise httpx.ConnectError("no coordinator")

    async def duplicate(*args, **kwargs):
        pytest.fail("A child must not create another server when its coordinator is unavailable")

    monkeypatch.setattr(httpx.AsyncClient, "post", unavailable)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", duplicate)
    with pytest.raises(ValueError, match="switcher is unavailable") as error:
        await manager.open(tmp_path)
    assert "private" not in str(error.value)
    assert manager.children == {}
    await manager.close()


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:8765/#token=private",
        "http://example.com:8765/#token=private",
        "http://127.0.0.1:8765/path#token=private",
        "http://127.0.0.1:8765/?redirect=remote#token=private",
        "http://127.0.0.1:8765/#token=",
        "http://127.0.0.1:99999/#token=private",
    ],
)
def test_browser_coordinator_requires_private_loopback_launch_link(url):
    with pytest.raises(ValueError, match="Invalid project server handshake") as error:
        ProjectManager(coordinator=url)
    assert "private" not in str(error.value)


def test_launcher_consumes_coordinator_before_project_commands_can_inherit_it(
    tmp_path, monkeypatch
):
    from smok.gui import launcher

    coordinator = "http://127.0.0.1:8765/#token=private"
    monkeypatch.setenv("SMOK_PROJECT_COORDINATOR", coordinator)
    observed = {}

    class StopBeforeServing(Exception):
        pass

    real_manager = launcher.ProjectManager

    def manager(*args, **kwargs):
        observed["coordinator"] = kwargs["coordinator"]
        return real_manager(*args, **kwargs)

    def service(*args, **kwargs):
        observed["environment"] = dict(os.environ)
        raise StopBeforeServing

    monkeypatch.setattr(launcher, "ProjectManager", manager)
    monkeypatch.setattr(launcher, "Service", service)
    with pytest.raises(StopBeforeServing):
        launcher.run(workspace=tmp_path, browser=False)
    assert observed["coordinator"] == coordinator
    assert "SMOK_PROJECT_COORDINATOR" not in observed["environment"]
