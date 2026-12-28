"""A project with no chosen model starts on one that is installed, with tested settings."""

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login
from test_loop import DONE, ScriptedModel

from smok.cli import parser, run_cli
from smok.diagnostics import diagnose
from smok.gui.config import Configuration
from smok.gui.model_catalog import ModelCatalog, choose_installed_model, rank_defaults
from smok.gui.server import create_app
from smok.gui.service import Service
from smok.models.profiles import resolve_model
from smok.tuning import TOOL_SET_LIMITS, TOOL_SETS

GEMMA = "ollama/gemma4:26b"


def server(models, *, requests=None):
    """An Ollama with these tags. A capability list of None means no metadata."""

    def handle(request):
        if requests is not None:
            requests.append(str(request.url))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name} for name in models]})
        if request.url.path == "/api/show":
            capabilities = models[json.loads(request.content)["model"]]
            return httpx.Response(200, json={"capabilities": capabilities} if capabilities else {})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": name} for name in models]})
        return httpx.Response(200, json={"models": []})

    return httpx.MockTransport(handle)


def offline():
    def handle(request):
        raise httpx.ConnectError("refused", request=request)

    return httpx.MockTransport(handle)


CHAT = ["completion", "tools"]
INSTALLED = {
    "aardvark:7b": CHAT,
    "gemma4:26b": CHAT,
    "abacus-text:3b": ["completion"],
    "aa-embed": ["embedding"],
    "aa-big:cloud": CHAT,
    "aa-unknown": None,
}


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    for name in ("SMOK_MODEL", "OLLAMA_BASE_URL", "OLLAMA_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ollama(monkeypatch):
    """Route the CLI's automatic choice to a scripted server, and record its adapters."""

    def install(transport):
        async def choose(config, **options):
            return await choose_installed_model(config, **{**options, "transport": transport})

        monkeypatch.setattr("smok.gui.model_catalog.choose_installed_model", choose)
        configs = []

        def create(config):
            configs.append(config)
            model = ScriptedModel([DONE])
            model.config, model.name = config, config.name
            return model

        monkeypatch.setattr("smok.cli.create_adapter", create)
        return configs

    return install


async def start(root, *flags):
    return await run_cli(parser().parse_args(["-C", str(root), "--no-checkpoints", *flags]))


async def test_first_prompt_uses_an_installed_model_with_its_tested_settings(
    tmp_path, ollama, capsys
):
    configs = ollama(server(INSTALLED))
    assert await start(tmp_path, "-p", "Hello") == 0
    config = configs[0]
    assert config.name == GEMMA
    assert (config.reasoning_effort, config.prompt_style) == ("none", "lean")
    assert config.context_window == 65536
    output = capsys.readouterr()
    assert GEMMA in output.err and "tested settings" in output.err
    assert config.tool_set == "minimal" and "MCP and team tools are off" in output.err
    # Scripts read stdout as JSONL; the notice must stay out of it.
    assert [json.loads(line) for line in output.out.splitlines()]
    assert not (tmp_path / ".smok/gui.json").exists()


async def test_a_setting_of_a_removed_feature_is_named_and_does_not_stop_smok(
    tmp_path, ollama, capsys
):
    ollama(server(INSTALLED))
    settings = tmp_path / ".smok" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"team": {"shadow_model": GEMMA}}))
    assert await start(tmp_path, "-p", "Hello", "--model", GEMMA) == 0
    assert "Smok no longer has it: team.shadow_model." in capsys.readouterr().err


async def test_chosen_model_is_saved_with_the_session_and_not_rechosen(tmp_path, ollama):
    configs = ollama(server({"aardvark:7b": CHAT}))
    await start(tmp_path, "-p", "First")
    configs = ollama(server({"gemma4:26b": CHAT}))
    await start(tmp_path, "--continue", "-p", "Second")
    assert configs[0].name == "ollama/aardvark:7b"


@pytest.mark.parametrize("source", ["flag", "environment", "saved", "config"])
async def test_an_explicit_choice_is_never_replaced(tmp_path, ollama, monkeypatch, source):
    requests, flags = [], []
    configs = ollama(server(INSTALLED, requests=requests))
    if source == "flag":
        flags = ["--model", "ollama/mine"]
    elif source == "environment":
        monkeypatch.setenv("SMOK_MODEL", "ollama/mine")
    elif source == "saved":
        Configuration(tmp_path).update({"default_model": "ollama/mine"})
    else:
        (tmp_path / "models.yaml").write_text("default_model: ollama/mine\n")
        flags = ["--config", str(tmp_path / "models.yaml")]
    assert await start(tmp_path, *flags, "-p", "Hello") == 0
    assert configs[0].name == "ollama/mine" and requests == []


@pytest.mark.parametrize(
    "transport,expected",
    [
        (offline(), "not reachable"),
        (server({}), "ollama pull"),
        (server({"abacus-text:3b": ["completion"], "aa-big:cloud": CHAT}), "ollama pull"),
    ],
)
async def test_no_usable_model_explains_itself_and_leaves_no_session(
    tmp_path, ollama, transport, expected
):
    configs = ollama(transport)
    with pytest.raises(ValueError, match=expected) as error:
        await start(tmp_path, "-p", "Hello")
    assert "--model" in str(error.value)
    assert configs == [] and not list(tmp_path.rglob("*.jsonl"))


async def test_missing_default_does_not_block_routes_or_modelless_actions(tmp_path, ollama):
    ollama(offline())
    assert await start(tmp_path, "--team", "--json") == 0
    (tmp_path / ".smok").mkdir(exist_ok=True)
    (tmp_path / ".smok/settings.json").write_text('{"team": {"routes": {"edit": "local/mine"}}}')
    assert await start(tmp_path, "-p", "Hello") == 0


async def test_choice_follows_the_endpoint_override(tmp_path):
    requests = []
    config = Configuration(tmp_path)
    selection = await choose_installed_model(
        config,
        base_url="http://127.0.0.1:9999/v1",
        transport=server({"gemma4:26b": CHAT}, requests=requests),
    )
    assert selection["selector"] == GEMMA
    assert all(url.startswith("http://127.0.0.1:9999/api/") for url in requests)


async def test_hidden_and_previously_failed_models_are_skipped(tmp_path):
    config = Configuration(tmp_path)
    config.update({"hidden_models": [GEMMA]})
    key = ModelCatalog._runtime_key(config.resolve("ollama/aardvark:7b"))
    (tmp_path / ".smok/model-readiness.json").write_text(
        json.dumps({"version": 1, "models": {key: {"status": "unsupported"}}})
    )
    installed = {**INSTALLED, "zebra:1b": CHAT}
    selection = await choose_installed_model(config, transport=server(installed))
    assert selection["selector"] == "ollama/zebra:1b"
    assert "tested" not in selection["reason"]


def test_ranking_prefers_proven_then_tested_then_bundled_then_name():
    def row(name, status="untested"):
        return {
            "selector": "ollama/" + name,
            "source": "local",
            "available": True,
            "kind": "chat",
            "tools": True,
            "runtime": {"status": status},
        }

    rows = [row("a"), row("qwen3.6:27b"), row("gemma4:26b"), row("z", "tools_tested"), row("b")]
    assert [r["selector"].removeprefix("ollama/") for r in rank_defaults(rows)] == [
        "z",
        "gemma4:26b",
        "qwen3.6:27b",
        "a",
        "b",
    ]


def test_tested_settings_yield_to_the_user_and_stay_out_of_baselines(tmp_path):
    config = Configuration(tmp_path)
    assert config.resolve(GEMMA).context_mode == "manual"
    config.update({"profiles": {GEMMA: {"context_mode": "auto", "prompt_style": "full"}}})
    changed = config.resolve(GEMMA)
    assert (changed.context_mode, changed.context_window) == ("auto", 32768)
    assert changed.prompt_style == "full" and changed.reasoning_effort == "none"
    plain = resolve_model(GEMMA)
    assert plain.reasoning_effort is None and plain.context_window == 32768


def test_gemma_ships_the_exact_profile_that_was_tested(tmp_path):
    tested = Path(__file__).parents[1] / "examples/models/phase13-local-validation.yaml"
    shipped = Configuration(tmp_path).resolve(GEMMA)
    assert replace(shipped, context_limits={}) == resolve_model(GEMMA, config_path=tested)


def test_every_reduced_tool_set_is_explained():
    assert TOOL_SET_LIMITS.keys() == TOOL_SETS.keys() - {"full"}
    notice = Path(__file__).parents[1] / "web/src/components/ToolLimits.tsx"
    assert all(f"  {name}: '" in notice.read_text() for name in TOOL_SET_LIMITS)


def test_app_reports_reduced_tools_and_restores_them_in_an_open_chat(tmp_path):
    def create(config):
        model = ScriptedModel([DONE])
        model.config, model.name = config, config.name
        return model

    service = Service(tmp_path, factory=create, model=GEMMA)
    app = create_app(tmp_path, service=service, token="launch-secret", origin=ORIGIN)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        view = service.open(model=GEMMA).view()
        assert view["state"]["context_settings"]["tool_set"] == "minimal"
        # The app's "Use all tools" button saves this one field.
        settings = client.get("/api/settings").json()
        body = {"revision": settings["revision"], "profiles": {GEMMA: {"tool_set": "full"}}}
        assert client.put("/api/settings", json=body).status_code == 200
        changed = client.get(f"/api/sessions/{view['id']}").json()["state"]["context_settings"]
        assert changed["tool_set"] == "full"
        assert changed["reasoning_effort"] == "none" and changed["context_window"] == 65536


async def test_doctor_names_the_model_only_after_checking_the_server(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.gui.model_catalog.choose_installed_model", choose_installed_model)

    def detail(report, identifier):
        return next(c for c in report["checks"] if c["id"] == identifier)

    report = await diagnose(tmp_path)
    assert report["model"] is None
    assert detail(report, "model")["detail"].startswith("No model is selected")
    assert detail(report, "connection")["status"] == "skipped"

    report = await diagnose(tmp_path, probe=True, choose=True, transport=server(INSTALLED))
    assert report["model"] == GEMMA and "tested settings" in detail(report, "model")["detail"]
    assert detail(report, "connection")["status"] == "ok"

    report = await diagnose(tmp_path, probe=True, choose=True, transport=offline())
    assert not report["ok"] and "not reachable" in detail(report, "connection")["detail"]
