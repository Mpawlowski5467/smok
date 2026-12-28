"""One-prompt acceptance checks use real foreground tools and the normal turn budget."""

import asyncio
import json
from dataclasses import replace

import pytest
from test_loop import DONE, STOP, agent, call
from test_phase5_team import model, setup

from smok.evidence import file_signature
from smok.permissions import allow
from smok.required_checks import validate_checks
from smok.types import Event, RuntimeHint


def command(value, **extra):
    return [call("run_shell", {"command": value, **extra}), STOP]


async def run(coder, *checks):
    return [e async for e in coder.run("Make the change.", required_checks=list(checks))]


def reports(events):
    return [e.data for e in events if e.type == "required_checks"]


def statuses(events):
    return [[row["status"] for row in r["checks"]] for r in reports(events)]


@pytest.mark.parametrize(
    "invalid",
    [
        "true",
        [None],
        [" "],
        [" true"],
        ["true "],
        ["true\nfalse"],
        ["true\x00"],
        ["true", "true"],
        ["a" * 501],
        [str(n) for n in range(9)],
        [str(n) * 401 for n in range(5)],
    ],
)
def test_validate_commands(invalid):
    with pytest.raises(ValueError):
        validate_checks(invalid)


async def test_omitted_check_gets_one_scoped_retry_and_no_false_answer(tmp_path):
    coder = agent(tmp_path, [DONE, DONE, DONE])
    events = await run(coder, "test -f proof")
    assert statuses(events) == [["missing"], ["missing"]]
    assert [r["retrying"] for r in reports(events)] == [True, False]
    assert events[-1].data["reason"] == "checks_unmet"
    assert not any(e.type == "text_delta" for e in events)
    assert "Done." not in json.dumps(coder.state())
    assert len(coder.model.histories) == 2
    for history in coder.model.histories:
        assert any(
            isinstance(block, RuntimeHint) and "test -f proof" in block.text
            for block in history[-1].content
        )
    assert "withheld" in str(coder.model.histories[1])
    assert "missing" in str(coder.model.histories[1])
    followup = [e async for e in coder.run("Explain.")]
    assert followup[-1].data["reason"] == "complete" and not reports(followup)
    assert "test -f proof" not in repr(coder.model.histories[-1])


async def test_failed_check_then_repair_and_success_counts_only_latest_attempt(tmp_path):
    check = "test -f result"
    coder = agent(
        tmp_path,
        [
            command(check),
            DONE,
            [call("write_file", {"path": "result", "content": "fixed"}), STOP],
            command(check),
            DONE,
        ],
        approver=allow,
        self_check=True,
    )
    events = await run(coder, check)
    assert statuses(events) == [["failed"], ["passed"]]
    assert events[-1].data["reason"] == "complete"
    assert [e.data["text"] for e in events if e.type == "text_delta"] == ["Done."]
    assert any(e.type == "self_check_started" for e in events)
    assert events[0].data["required_checks"] == [check]
    assert [row["ok"] for row in coder.tools.shell_evidence] == [False, True]


async def test_old_pass_and_similar_command_do_not_count(tmp_path):
    check = "test -d ."
    coder = agent(
        tmp_path, [command(check), DONE, command(check + " && true"), DONE, DONE], approver=allow
    )
    assert statuses(await run(coder, check)) == [["passed"]]
    events = await run(coder, check)
    assert statuses(events) == [["missing"], ["missing"]]
    assert events[-1].data["reason"] == "checks_unmet"


@pytest.mark.parametrize("kind", ["denied", "invalid", "failed"])
async def test_later_unsuccessful_attempt_invalidates_earlier_pass(tmp_path, kind):
    attempts = 0

    async def approve(_):
        nonlocal attempts
        attempts += 1
        return kind != "denied" or attempts == 1

    (tmp_path / "source").write_text("ok")
    check = "grep -q ok source"
    turns = [command(check)]
    if kind == "failed":
        turns.append(command("printf changed > source"))
    turns += [command(check, **({"timeout_seconds": 0} if kind == "invalid" else {})), DONE]
    coder = agent(tmp_path, turns, approver=approve, max_iterations=len(turns))
    events = await run(coder, check)
    assert statuses(events) == [["denied" if kind == "denied" else "failed"]]
    assert events[-1].data["reason"] == "checks_unmet"


async def test_denial_cannot_be_retried_by_gate_or_through_timeout_change(tmp_path):
    coder = agent(tmp_path, [command("true"), command("true", timeout_seconds=5), DONE])
    events = await run(coder, "true")
    assert sum(e.type == "permission_requested" for e in events) == 1
    assert statuses(events) == [["denied"]] and not reports(events)[0]["retrying"]
    assert events[-1].data["reason"] == "checks_unmet"
    assert coder.tools.shell_evidence == []


async def test_recheck_only_outdated_command_after_later_edit(tmp_path):
    first, second = "test -d .", "test -f source"
    coder = agent(
        tmp_path,
        [
            command(first),
            [call("write_file", {"path": "source", "content": "added"}), STOP],
            command(second),
            DONE,
            command(first),
            DONE,
        ],
        approver=allow,
    )
    events = await run(coder, first, second)
    assert statuses(events) == [["stale", "passed"], ["passed", "passed"]]
    assert events[-1].data["reason"] == "complete"


async def test_external_change_during_final_response_blocks_completion(tmp_path):
    coder = agent(tmp_path, [command("true"), DONE, DONE], approver=allow)
    events = []
    async for event in coder.run("Check", required_checks=["true"]):
        events.append(event)
        if event.type == "model_started" and event.data["iteration"] == 2:
            (tmp_path / "source").write_text("changed")
    assert statuses(events) == [["stale"], ["stale"]]
    assert events[-1].data["reason"] == "checks_unmet"


@pytest.mark.parametrize("kind", ["background_running", "unavailable", "stale"])
async def test_missing_stable_evidence_blocks_completion(tmp_path, monkeypatch, kind):
    check = "printf changed > source" if kind == "stale" else "true"
    coder = agent(tmp_path, [command(check), DONE], approver=allow, max_iterations=2)
    if kind == "unavailable":
        (tmp_path / "source").write_text("oversize")
        monkeypatch.setattr("smok.workbench.lab.MAX_FILE", 1)
    if kind == "background_running":
        await coder.tools.jobs.start("sleep 10")
    try:
        events = await run(coder, check)
        assert statuses(events) == [[kind]]
        assert events[-1].data["reason"] == "checks_unmet"
    finally:
        await coder.tools.close()


async def test_shell_override_is_observed_without_persisting_it(tmp_path, monkeypatch):
    async def mocked_docker(**kwargs):
        assert kwargs["sandbox"].backend == "docker"
        return "Exit code: 0\n"

    monkeypatch.setattr("smok.tools.registry.run_shell", mocked_docker)
    coder = agent(tmp_path, [command("true"), DONE], approver=allow)
    coder.tools.sandbox = replace(coder.tools.sandbox, backend="docker")
    assert statuses(await run(coder, "true")) == [["passed"]]
    observed = coder.tools.shell_evidence[0]["file_evidence"]["signature"]
    assert observed != file_signature(tmp_path)["signature"]
    assert coder.tools.settings.sandbox.backend == "host"


async def test_primary_checks_are_shared_across_escalation(tmp_path):
    local = model(turns=[command("true"), command("false")])
    frontier = model("frontier/editor", [command("test -d ."), DONE], local=False)
    coder, _ = setup(
        tmp_path,
        primary=local,
        full_auto=True,
        settings={"ladder": ["local/main", "frontier/editor"], "stall_threshold": 1},
        factory=lambda config: frontier if not config.local else local,
    )
    events = await run(coder, "true", "test -d .")
    assert any(e.type == "escalation" for e in events)
    assert statuses(events) == [["passed", "passed"]]
    assert events[-1].data["reason"] == "complete"
    assert "REQUIRED CHECKS" in repr(frontier.histories[0])
    await coder.tools.close()


async def test_plan_rejects_before_model_or_budget_and_closed_turn_clears_checks(tmp_path):
    coder = agent(tmp_path, [DONE])
    coder.set_mode("plan")
    with pytest.raises(ValueError, match="Build"):
        await run(coder, "true")
    assert coder.budget.turns == 0 and not coder.model.histories
    coder.set_mode("build")
    stream = coder.run("Start", required_checks=["true"])
    assert (await anext(stream)).type == "turn_started"
    await stream.aclose()
    events = [e async for e in coder.run("Unrelated question")]
    assert not reports(events)
    assert events[-1].data["reason"] == "complete"
    assert "REQUIRED CHECKS" not in repr(coder.model.histories[-1])


async def test_deadline_is_not_extended_by_retry(tmp_path):
    async def wait(_):
        await asyncio.Event().wait()

    coder = agent(tmp_path, [DONE, command("true")], approver=wait, turn_timeout=0.1)
    events = await run(coder, "true")
    assert [r["retrying"] for r in reports(events)] == [True, False]
    assert events[-1].data["reason"] == "time_limit" and not coder.running
    assert not coder.tools.shell_evidence


async def test_whitespace_is_not_a_completed_answer(tmp_path):
    empty = [Event("text_delta", {"text": " \n\t"}), Event("stop", {"reason": "stop"})]
    coder = agent(tmp_path, [empty, empty])
    events = await run(coder)
    assert events[-1].data["reason"] == "error"
    assert sum(e.type == "model_retry" for e in events) == 1


async def test_change_during_checkpoint_completion_withholds_answer(tmp_path):
    from smok.checkpoints import Checkpoints

    coder = agent(
        tmp_path, [command("true"), DONE], approver=allow, checkpoints=Checkpoints(tmp_path)
    )
    events = []
    async for event in coder.run("Verify", required_checks=["true"]):
        events.append(event)
        if event.type == "checkpoint_finished":
            (tmp_path / "source").write_text("Edited after the model replied")
    assert statuses(events) == [["stale"]]
    assert events[-1].data["reason"] == "checks_unmet"
    assert not any(e.type == "text_delta" for e in events)
    assert "Done." not in json.dumps(coder.state())
    assert coder._required_checks is None


@pytest.mark.parametrize("changed", [False, True])
async def test_shadow_reports_only_a_checked_final_response(tmp_path, monkeypatch, changed):
    from test_phase5_lab import repository

    repository(tmp_path)
    answer = "Primary response"
    primary = model(
        "frontier/main",
        [command("true"), [Event("text_delta", {"text": answer}), DONE[-1]]],
        local=False,
    )
    coder, team = setup(
        tmp_path, primary=primary, full_auto=True, settings={"shadow_model": "local/shadow"}
    )
    waiting = asyncio.Event()

    async def shadow(*args, **kwargs):
        await waiting.wait()
        if changed:
            (tmp_path / "calc.py").write_text("answer = 1\n")
        return {"summary": "Shadow response", "reason": "complete"}

    monkeypatch.setattr(team, "worker", shadow)
    from smok.required_checks import RequiredChecks

    assess = RequiredChecks.assess

    async def reviewed(*args, **kwargs):
        result = await assess(*args, **kwargs)
        waiting.set()
        return result

    monkeypatch.setattr(RequiredChecks, "assess", reviewed)
    try:
        events = await asyncio.wait_for(run(coder, "true"), timeout=10)
        report = next(e.data for e in events if e.type == "shadow_finished")
        assert report["eligible"] is not changed
        assert report["primary_summary"] == ("" if changed else answer)
        assert events[-1].data["reason"] == ("checks_unmet" if changed else "complete")
        if changed:
            assert answer not in repr(events) and answer not in repr(coder.state())
    finally:
        await coder.tools.close()


def test_streaming_hash_compares_large_files_without_relaxing_copy_limits(tmp_path, monkeypatch):
    from smok.workbench import lab

    root = tmp_path / "project"
    root.mkdir()
    target = tmp_path / "copy"
    target.mkdir()
    path = root / "trace"
    path.write_bytes(b"0" * (lab.MAX_COPY_FILE + 1))
    first = file_signature(root)["signature"]
    with path.open("r+b") as output:
        output.seek(-1, 2)
        output.write(b"1")
    assert file_signature(root)["signature"] != first
    with pytest.raises(ValueError, match="Experiment copy exceeds"):
        lab._capture(root, target)
    assert not (target / "trace").exists()
    monkeypatch.setattr(lab, "MAX_BYTES", path.stat().st_size)
    (root / "second").write_text("over total")
    assert "signature" not in file_signature(root)


@pytest.mark.parametrize("later,status", [(None, "passed"), ("changed", "stale")])
async def test_a_turn_that_runs_out_of_steps_still_compares_its_checks(tmp_path, later, status):
    (tmp_path / "source").write_text("ok")
    turns = [command("grep -q ok source")]
    turns.append(command("printf ok-changed > source" if later else "true"))
    coder = agent(tmp_path, turns, approver=allow, max_iterations=2)
    events = await run(coder, "grep -q ok source", "test -f never-run")
    # What passed on the files as they are still counts; the turn itself did not finish.
    assert events[-1].data["reason"] == "iteration_limit"
    assert statuses(events) == [[status, "missing"]]


async def test_a_turn_that_runs_out_of_time_still_compares_its_checks(tmp_path):
    waiting = asyncio.Event()

    async def approve(request):
        if "sleepy" in str(request):
            waiting.set()
            await asyncio.Event().wait()
        return True

    turns = [command("true"), command("echo sleepy")]
    coder = agent(tmp_path, turns, approver=approve, turn_timeout=3)
    events = await run(coder, "true")
    assert waiting.is_set() and events[-1].data["reason"] == "time_limit"
    assert statuses(events) == [["passed"]]


async def test_a_turn_that_ends_with_an_error_still_compares_its_checks(tmp_path):
    from smok.models.base import ModelError

    coder = agent(tmp_path, [command("true"), [ModelError("gone")]], approver=allow)
    events = await run(coder, "true")
    assert events[-1].data["reason"] == "error" and statuses(events) == [["passed"]]
