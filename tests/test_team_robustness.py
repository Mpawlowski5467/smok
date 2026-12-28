"""Escalation, worker time limits, and job slots behave over a long session."""

import asyncio
import json

import pytest

from smok.tools.files import ToolError
from smok.types import Message, Text
from tests.test_phase5_team import DONE, STOP, call, model, setup


async def test_escalation_keeps_earlier_turns_and_valid_handoff(tmp_path):
    local = model(turns=[[call("run_shell", {"command": "exit 1"}), STOP]])
    frontier = model("frontier/editor", [DONE], local=False)
    agent, _team = setup(
        tmp_path,
        primary=local,
        full_auto=True,
        settings={"ladder": ["local/main", "frontier/editor"], "stall_threshold": 1},
        factory=lambda c: frontier if not c.local else local,
    )
    agent.messages = [
        Message("user", [Text("Earlier request: keep the API stable.")]),
        Message("assistant", [Text("Understood.")]),
    ]
    events = [e async for e in agent.run("Fix failure")]
    history = frontier.histories[0]
    assert "keep the API stable" in history[0].content[0].text
    assert "Prior attempt summary" in history[-1].content[0].text
    handoff = json.loads(next(e for e in events if e.type == "escalation").data["handoff"])
    assert handoff["task"] == "Fix failure"
    await agent.tools.close()


async def test_oversized_handoff_evidence_stays_parseable_and_keeps_the_task(tmp_path):
    agent, team = setup(tmp_path)
    agent.current_prompt = "Repair the importer"
    agent.messages = [Message("user", [Text("x" * 9000)]) for _ in range(6)]
    value = json.loads(team.evidence())
    assert value["task"] == "Repair the importer" and len(team.evidence()) <= 12000
    await agent.tools.close()


async def test_worker_time_limit_excludes_time_waiting_for_the_user(tmp_path):
    agent, team = setup(tmp_path)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05) as limit:
            team.worker_limits.add(limit)
            async with team.awaiting_user():
                await asyncio.sleep(0.15)  # the user is away; no work time is consumed
            assert not limit.expired()
            await asyncio.sleep(0.2)  # actual work still has its limit
    team.worker_limits.discard(limit)
    await agent.tools.close()


async def test_a_question_is_asked_while_another_worker_runs_out_of_time(tmp_path):
    agent, team = setup(tmp_path)
    asked = []

    async def slow_to_stop():
        async with asyncio.timeout(0.02) as limit:
            team.worker_limits.add(limit)
            try:
                await asyncio.sleep(5)
            finally:
                assert limit.expired()
                async with asyncio.timeout(5) as other:
                    team.worker_limits.add(other)
                    async with team.awaiting_user():
                        asked.append((limit.when() is not None, other.when()))
                    assert other.when() is not None

    with pytest.raises(TimeoutError):
        await slow_to_stop()
    assert asked == [(True, None)] and team.pauses == 0 and not team.paused
    await agent.tools.close()


async def test_finished_jobs_free_their_slot(tmp_path):
    agent, _team = setup(tmp_path)
    jobs = agent.tools.jobs
    for _ in range(40):
        result = json.loads(await jobs.start("true"))
        await jobs.jobs[result["id"]]["task"]
    assert len(jobs.jobs) <= 32
    for _ in range(4):
        await jobs.start("sleep 30")
    with pytest.raises(ToolError, match="4 running"):
        await jobs.start("true")
    await agent.tools.close()


def test_budget_share_caps_one_worker_without_touching_shared_limits():
    from smok.usage import BudgetExceeded, BudgetShare, RunBudget
    from tests.test_phase5_team import config

    cfg = config()  # 128 output tokens reserved per request
    shared = RunBudget(tokens=2000)
    first, second = BudgetShare(shared, 500), BudgetShare(shared, 500)
    reservation = first.reserve(cfg, 300)
    with pytest.raises(BudgetExceeded, match="its share"):
        first.reserve(cfg, 300)  # 428 pending + 428 needed exceeds this worker's 500
    assert second.reserve(cfg, 300)  # a sibling is unaffected
    first.settle(reservation, cfg, {"input_tokens": 300, "output_tokens": 20, "source": "provider"})
    assert first.spent == 320 and shared.usage.input_tokens == 300
    # Attributes the loop reads still come from the shared budget.
    assert first.tokens == 2000 and first.requests == shared.requests == 2


def test_helpers_share_one_request_limit_that_starts_again_with_each_message():
    from smok.usage import BudgetExceeded, BudgetShare, RunBudget
    from tests.test_phase5_team import config

    cfg = config()
    shared = RunBudget()
    shared.start_turn()
    first, second = BudgetShare(shared, requests=3), BudgetShare(shared, requests=3)
    for _ in range(5):
        shared.reserve(cfg, 10)  # the user's own model
    assert first.reserve(cfg, 10) and second.reserve(cfg, 10) and first.reserve(cfg, 10)
    for share in (first, second):
        with pytest.raises(BudgetExceeded, match="limit of 3 model requests for one message"):
            share.reserve(cfg, 10)
    assert shared.reserve(cfg, 10) and (shared.requests, shared.helper_requests) == (9, 3)
    shared.start_turn()
    assert second.reserve(cfg, 10) and shared.helper_requests == 1


async def test_delegated_workers_each_get_an_equal_share_of_the_token_budget(tmp_path):
    from smok.types import Event
    from smok.usage import RunBudget

    shares = []

    class Worker:
        def __init__(self, cfg):
            self.name, self.config = cfg.name, cfg

        async def stream(self, system, messages, tools):
            yield Event("text_delta", {"text": "answer"})
            yield Event("usage", {"input_tokens": 10, "output_tokens": 2})
            yield Event("stop", {"reason": "stop"})

    agent, team = setup(tmp_path, factory=Worker, budget=RunBudget(tokens=90_000))
    original = team.worker

    async def worker(*args, **kwargs):
        shares.append(kwargs.get("token_share"))
        return await original(*args, **kwargs)

    team.worker = worker
    await team.execute(
        "delegate",
        {"tasks": [{"task": "Find A", "role": "explore"}, {"task": "Find B", "role": "plan"}]},
    )
    assert shares == [45_000, 45_000]
    await agent.tools.close()


async def test_background_jobs_and_language_servers_start_without_provider_keys(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    monkeypatch.setenv("SMOK_UNRELATED", "visible")
    agent, _team = setup(tmp_path)
    jobs = agent.tools.jobs
    started = json.loads(await jobs.start("env"))
    await jobs.jobs[started["id"]]["task"]
    output = json.loads(jobs.poll(started["id"]))["output"]
    assert "secret-value" not in output and "SMOK_UNRELATED=visible" in output

    await agent.tools.close()

    import smok.lsp as lsp
    from smok.settings import LanguageServer
    from smok.tools.files import Workspace

    captured = {}

    async def spawn(*_command, **options):
        captured.update(options)
        raise OSError("stop after capturing the environment")

    monkeypatch.setattr(lsp.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(lsp.shutil, "which", lambda _name: "/usr/bin/true")
    monkeypatch.setattr(lsp.os, "access", lambda *_args: False)
    client = lsp.LSPClient(Workspace(tmp_path), LanguageServer("python", (".py",), ("pylsp",)))
    with pytest.raises(OSError, match="capturing"):
        await client.start()
    assert "ANTHROPIC_API_KEY" not in captured["env"]
    assert captured["env"]["SMOK_UNRELATED"] == "visible"
