"""CLI resume keeps user preferences, never yesterday's unverified capacity."""

from dataclasses import replace

import pytest
from test_loop import DONE, ScriptedModel

from smok.cli import parser, run_cli
from smok.gui.config import Configuration
from smok.journal import Journal
from smok.models.context_limits import apply_context_limits

SELECTOR = "native:claude-code:opus"


@pytest.fixture
def models(monkeypatch):
    created = []

    def create(config):
        # Match production create_adapter's normalization without inference.
        model = ScriptedModel([DONE])
        model.config = apply_context_limits(config)
        model.name = config.name
        created.append(model)
        return model

    async def forbidden(*args, **kwargs):
        raise AssertionError("CLI resume fixtures must not access providers")

    monkeypatch.setattr("smok.cli.create_adapter", create)
    monkeypatch.setattr("httpx.AsyncClient.request", forbidden)
    monkeypatch.setattr("smok.connections.transport.Lines.open", forbidden)
    monkeypatch.setattr("smok.gui.credentials.CredentialStore.read", lambda _: None)
    monkeypatch.delenv("SMOK_MODEL", raising=False)
    monkeypatch.delenv("SMOK_CONFIG", raising=False)
    return created


def saved_session(root, settings):
    journal = Journal(root)
    journal.save(
        {
            "version": 1,
            "model": SELECTOR,
            "primary_model": SELECTOR,
            "mode": "build",
            "messages": [],
            "todos": [],
            "pins": [],
            "usage": {},
            "turns": 0,
            "context_settings": settings,
        }
    )
    journal.close()
    return journal.id


async def run(root, extra):
    return await run_cli(
        parser().parse_args(
            [
                "-C",
                str(root),
                "--no-checkpoints",
                "--no-self-check",
                "--json",
                "-p",
                "Continue",
                *extra,
            ]
        )
    )


async def test_auto_resume_discards_historical_runtime_and_advertised_limits(
    tmp_path, models, capsys
):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "auto",
            "context_window": 1_000_000,
            "context_limits": {
                "mode": "auto",
                "runtime_context_tokens": 1_000_000,
                "runtime_source": "Claude Code result: contextWindow",
                "model_max_tokens": 2_000_000,
                "max_output_tokens": 128_000,
                "working_tokens": 1_000_000,
                "manual_context_tokens": 2_000_000,
            },
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_mode == "auto" and config.context_window == 65_536
    assert config.context_limits["runtime_context_tokens"] is None
    assert config.context_limits["model_max_tokens"] is None
    assert config.context_limits["max_output_tokens"] is None
    assert config.context_limits["manual_context_tokens"] is None
    assert config.context_identity is None
    _, state, _ = Journal.read(tmp_path / ".smok" / "sessions" / f"{session}.jsonl")
    assert state["context_settings"]["context_mode"] == "auto"
    assert state["context_settings"]["context_window"] == 65_536


async def test_manual_resume_recovers_preference_before_old_runtime_clamp(tmp_path, models, capsys):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 32_768,
            "context_limits": {
                "mode": "manual",
                "manual_context_tokens": 196_608,
                "runtime_context_tokens": 32_768,
                "model_max_tokens": 32_768,
                "working_tokens": 32_768,
            },
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_mode == "manual" and config.context_window == 196_608
    assert config.context_limits["manual_context_tokens"] == 196_608
    assert config.context_limits["runtime_context_tokens"] is None
    assert config.context_limits["model_max_tokens"] is None


@pytest.mark.parametrize("invalid", [True, "196608", 196608.0, -1, 0, 1023, 16_777_217])
async def test_manual_resume_ignores_invalid_saved_preference(tmp_path, models, capsys, invalid):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 32_768,
            "context_limits": {
                "manual_context_tokens": invalid,
                "runtime_context_tokens": 1_000_000,
            },
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_window == 32_768
    assert config.context_limits["manual_context_tokens"] == 32_768
    assert config.context_limits["runtime_context_tokens"] is None


async def test_legacy_saved_context_window_retains_manual_meaning(tmp_path, models, capsys):
    session = saved_session(tmp_path, {"context_window": 98_304})
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    assert models[0].config.context_mode == "manual"
    assert models[0].config.context_window == 98_304


@pytest.mark.parametrize("resume", [False, True])
async def test_explicit_context_window_sets_manual_and_overrides_saved_auto(
    tmp_path, models, capsys, resume
):
    extra = ["--model", SELECTOR]
    if resume:
        session = saved_session(
            tmp_path,
            {
                "context_mode": "auto",
                "context_window": 1_000_000,
                "context_limits": {"runtime_context_tokens": 1_000_000},
            },
        )
        extra = ["--resume", session]
    assert await run(tmp_path, [*extra, "--context-window", "98304"]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_mode == "manual" and config.context_window == 98_304
    assert config.context_limits["manual_context_tokens"] == 98_304


async def test_explicit_window_overrides_existing_manual_profile_metadata(tmp_path, models, capsys):
    Configuration(tmp_path, load_keys=False).update(
        {"profiles": {SELECTOR: {"context_mode": "manual", "context_window": 32_768}}}
    )
    assert await run(tmp_path, ["--model", SELECTOR, "--context-window", "98304"]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_window == 98_304
    assert config.context_limits["manual_context_tokens"] == 98_304


async def test_saved_manual_preference_overrides_existing_profile_derived_preference(
    tmp_path, models, capsys
):
    Configuration(tmp_path, load_keys=False).update(
        {"profiles": {SELECTOR: {"context_mode": "manual", "context_window": 32_768}}}
    )
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 32_768,
            "context_limits": {"manual_context_tokens": 196_608, "runtime_context_tokens": 32_768},
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    assert models[0].config.context_window == 196_608
    assert models[0].config.context_limits["manual_context_tokens"] == 196_608


async def test_saved_output_preference_recovers_before_historical_runtime_clamp(
    tmp_path, models, capsys
):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 98_304,
            "max_output_tokens": 4096,
            "context_limits": {
                "configured_output_tokens": 16_384,
                "max_output_tokens": 4096,
                "runtime_context_tokens": 32_768,
            },
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.max_output_tokens == 16_384
    assert config.context_limits["configured_output_tokens"] == 16_384
    assert config.context_limits["max_output_tokens"] is None


async def test_explicit_output_override_wins_over_saved_and_profile_derived_policy(
    tmp_path, models, capsys
):
    Configuration(tmp_path, load_keys=False).update(
        {"profiles": {SELECTOR: {"max_output_tokens": 8192}}}
    )
    session = saved_session(
        tmp_path,
        {
            "context_mode": "auto",
            "max_output_tokens": 4096,
            "context_limits": {"configured_output_tokens": 16_384},
        },
    )
    assert await run(tmp_path, ["--resume", session, "--max-output-tokens", "2048"]) == 0
    capsys.readouterr()
    assert models[0].config.max_output_tokens == 2048
    assert models[0].config.context_limits["configured_output_tokens"] == 2048


async def test_context_flag_does_not_discard_saved_unclamped_output_preference(
    tmp_path, models, capsys
):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 65_536,
            "max_output_tokens": 4096,
            "context_limits": {"configured_output_tokens": 16_384},
        },
    )
    assert await run(tmp_path, ["--resume", session, "--context-window", "98304"]) == 0
    capsys.readouterr()
    assert models[0].config.context_window == 98_304
    assert models[0].config.max_output_tokens == 16_384


@pytest.fixture
def fresh_capacity(monkeypatch):
    resolve = Configuration.resolve

    def fresh(self, *args, **kwargs):
        config = resolve(self, *args, **kwargs)
        return apply_context_limits(
            replace(config, context_limits={}),
            {
                "runtime_context_tokens": 131_072,
                "runtime_source": "Claude Code result: contextWindow",
                "max_output_tokens": 8192,
                "output_source": "Claude Code result: maxOutputTokens",
            },
        )

    monkeypatch.setattr(Configuration, "resolve", fresh)


async def test_resume_keeps_fresh_limits_while_discarding_historical_limits(
    tmp_path, models, capsys, fresh_capacity
):
    session = saved_session(
        tmp_path,
        {
            "context_mode": "manual",
            "context_window": 32_768,
            "context_limits": {
                "manual_context_tokens": 196_608,
                "runtime_context_tokens": 32_768,
                "max_output_tokens": 4096,
            },
        },
    )
    assert await run(tmp_path, ["--resume", session]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_window == 131_072
    assert config.context_limits["manual_context_tokens"] == 196_608
    assert config.context_limits["runtime_context_tokens"] == 131_072
    assert config.context_limits["max_output_tokens"] == 8192


async def test_output_flag_does_not_shrink_manual_preference_to_current_runtime(
    tmp_path, models, capsys, fresh_capacity
):
    Configuration(tmp_path, load_keys=False).update(
        {"profiles": {SELECTOR: {"context_mode": "manual", "context_window": 196_608}}}
    )
    assert await run(tmp_path, ["--model", SELECTOR, "--max-output-tokens", "2048"]) == 0
    capsys.readouterr()
    config = models[0].config
    assert config.context_window == 131_072
    assert config.context_limits["manual_context_tokens"] == 196_608
    assert config.max_output_tokens == 2048


@pytest.mark.parametrize("metadata", [None, [], "1000000"])
async def test_malformed_saved_metadata_fails_before_adapter_creation(tmp_path, models, metadata):
    session = saved_session(tmp_path, {"context_mode": "auto", "context_limits": metadata})
    with pytest.raises(ValueError, match="Invalid saved context metadata"):
        await run(tmp_path, ["--resume", session])
    assert models == []


async def test_a_resumed_session_keeps_its_step_limit_unless_one_is_given(tmp_path, models, capsys):
    session = saved_session(tmp_path, {})
    path = tmp_path / ".smok" / "sessions" / f"{session}.jsonl"

    def saved():
        return Journal.read(path)[1]["max_iterations"]

    assert await run(tmp_path, ["--resume", session, "--max-iterations", "7"]) == 0
    assert saved() == 7
    assert await run(tmp_path, ["--resume", session]) == 0
    assert saved() == 7
    assert await run(tmp_path, ["--resume", session, "--max-iterations", "30"]) == 0
    assert saved() is None
    capsys.readouterr()
    with pytest.raises((SystemExit, ValueError)):
        await run(tmp_path, ["--max-iterations", "0"])
