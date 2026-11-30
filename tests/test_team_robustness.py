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
