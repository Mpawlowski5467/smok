"""Real command outcomes must stay distinct from process completion and verified work."""

import asyncio
import json

import pytest
from test_workbench_cancellation import setup

from smok.loop import REFUSED
from smok.permissions import allow
from smok.types import Event
from smok.workbench import Workbench
from smok.workbench.lab import Lab
from smok.workbench.outcomes import outcome


@pytest.mark.parametrize(
    ("kind", "data", "permitted", "expected"),
    [
        ("promise", {"command": "printf check"}, False, "denied"),
        ("promise", {"command": "exit 17"}, True, "failed"),
        ("promise", {"command": "sleep 3", "timeout_seconds": 1}, True, "timed_out"),
        ("compare", {"command": "printf measured", "variants": [{}, {}]}, True, "measured"),
        (
            "hypotheses",
            {
                "command": "printf ambiguous",
                "hypotheses": [
                    {"title": "A", "expect": {"exit_code": 0}},
                    {"title": "B", "expect": {"exit_code": 0}},
                ],
            },
            True,
            "inconclusive",
        ),
        ("promise", {"command": "cat value.txt"}, True, "verified"),
    ],
)
async def test_real_lab_outcomes_persist_and_only_verified_check_unlocks_dependencies(
    tmp_path, kind, data, permitted, expected
):
    (tmp_path / "value.txt").write_text("unchanged\n")
    service, runtime, session = setup(tmp_path)
    run = runtime.begin(session, kind)
    dependent = service.workbench.mutate(
        "create_task", {"title": "Dependent", "dependencies": [run["task_id"]]}
    )["tasks"][-1]

    async def deny(_):
        return False

    lab = Lab(tmp_path, session.agent.tools.settings, permission_mode="ask")
    runtime.launch(session, run, lambda: lab.run(kind, data, allow if permitted else deny))
    await session.task
    assert runtime.view(run["id"])["status"] == expected
    assert json.loads(runtime.path(run["id"]).read_text())["status"] == expected
    task = service.workbench.snapshot()["tasks"][0]
    assert task["status"] == expected
    assert task["receipt"]["outcome"] == expected
    assert not session.verification["final_bytes_verified"]  # Scope is in the lab evidence.
    if expected == "verified":
        assert service.workbench.start(session.id, "prompt", {"task_id": dependent["id"]})
    else:
        with pytest.raises(ValueError, match="dependencies first"):
            service.workbench.start(session.id, "prompt", {"task_id": dependent["id"]})
    assert (tmp_path / "value.txt").read_text() == "unchanged\n"
    await runtime.close()
    await service.close()


async def test_timeout_exception_is_not_generic_failed_or_completed(tmp_path):
    service, runtime, session = setup(tmp_path)
    run = runtime.begin(session, "consultation")

    async def timeout():
        async with asyncio.timeout(0):
            await asyncio.sleep(1)

    runtime.launch(session, run, timeout)
    await session.task
    assert runtime.view(run["id"])["status"] == "timed_out"
    assert service.workbench.snapshot()["tasks"][0]["status"] == "timed_out"
    await service.close()


@pytest.mark.parametrize(
    ("content", "error", "expected"),
    [
        ("Exit code: 17\nFailure", False, "failed"),
        ("Permission denied. Do not retry this action without user direction.", True, "denied"),
        (REFUSED, True, "denied"),
        ("Timed out after 1 seconds", True, "timed_out"),
    ],
)
def test_failed_tool_cannot_make_task_complete_even_without_verification_checks(
    tmp_path, content, error, expected
):
    workbench = Workbench(tmp_path)
    identifier = workbench.start("session", "prompt", {"prompt": "Run a command"})
    workbench.observe(
        identifier,
        Event(
            "tool_call",
            {
                "id": "call",
                "name": "run_shell",
                "arguments": '{"command":"check"}',
            },
        ),
    )
    workbench.observe(
        identifier,
        Event(
            "tool_result",
            {
                "id": "call",
                "content": content,
                "is_error": error,
            },
        ),
    )
    task = workbench.finish(identifier, {"completion": "complete"})["tasks"][0]
    assert task["activity"][0]["status"] == expected
    assert task["status"] == "needs_review"
    workbench.close()


def test_expected_nonzero_measurements_are_not_general_verification():
    failure = {"status": "failed", "exit_code": 23}
    assert outcome("failure", {"status": "passed", "result": failure}) == "measured"
    assert outcome("compare", {"status": "measured", "runs": [failure]}) == "measured"
    assert outcome("hypotheses", {"status": "measured", "result": failure}) == "measured"
    assert outcome("browser", {"status": "passed"}) == "measured"
    assert outcome("promise", {"status": "passed"}) == "measured"
    assert outcome("consultation", {"status": "incomplete"}) == "inconclusive"
    assert (
        outcome("promise", {"status": "unverified", "broken_result": {"status": "denied"}})
        == "denied"
    )


def test_manual_status_cannot_claim_verification_without_source_evidence(tmp_path):
    workbench = Workbench(tmp_path)
    with pytest.raises(ValueError, match="valid task status"):
        workbench.mutate("create_task", {"title": "Claim", "status": "verified"})
    identifier = workbench.start("session", "promise", {"prompt": "Claim"})
    assert (
        workbench.finish(identifier, {"completion": "verified"})["tasks"][0]["status"]
        == "needs_review"
    )
    workbench.close()


def test_legacy_completed_receipts_are_repaired_without_overriding_later_user_decisions(tmp_path):
    workbench = Workbench(tmp_path)
    runs = []
    for name in ("Old denial", "Reviewed measurement"):
        identifier = workbench.start("session", "promise", {"prompt": name})
        started = workbench.snapshot()["tasks"][-1]["attempts"][-1]["started_at"]
        workbench.finish(identifier, {"completion": "action_finished"})
        runs.append(
            {
                "task_id": identifier,
                "kind": "promise",
                "status": "completed",
                "started_at": started,
                "result": {"status": "denied"},
            }
        )
    workbench.mutate("update_task", {"id": runs[1]["task_id"], "status": "completed"})
    workbench.reconcile_runs(runs)
    saved = workbench.snapshot()
    assert saved["tasks"][0]["status"] == "denied"
    assert saved["tasks"][0]["receipt"]["outcome"] == "denied"
    assert saved["tasks"][1]["status"] == "completed"
    workbench.reconcile_runs(runs)
    assert workbench.snapshot() == saved
    workbench.close()
