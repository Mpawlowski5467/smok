"""A request that nobody answers in time is not done, and is not called a refusal."""

import json

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, wait_for
from test_gui import setup as gui
from test_loop import DONE, STOP, agent, call
from test_phase5_team import prepared, setup
from test_required_checks import command, run, statuses

from smok.extensions.workflows import connect_mcp
from smok.gui.verification import VerificationRecorder, load_report, save_report
from smok.permissions import TurnedDown, Unanswered
from smok.tools.files import ToolError
from smok.types import Event
from smok.workbench.lab import Lab
from smok.workbench.outcomes import outcome
from smok.workbench.store import Workbench

IDENTIFIER = "20261227T120000Z-abcdef12"
REFUSED = "Permission denied. Do not retry this action without user direction."


def nobody(asked):
    async def approver(request):
        asked.append(request)
        return Unanswered()

    return approver


def of(events, kind):
    return [event.data for event in events if event.type == kind]


async def test_a_missed_request_is_marked_for_the_person_and_not_waited_for_twice(tmp_path):
    asked = []
    shell = [call("run_shell", {"command": "touch made", "timeout_seconds": 5}), STOP]
    again = [call("run_shell", {"command": "touch made"}), STOP]
    coder = agent(tmp_path, [shell, again, DONE, again, DONE], approver=nobody(asked))
    events = [e async for e in coder.run("Make it")]
    first, second = of(events, "permission_resolved")
    assert first["approved"] is False and first["unanswered"] is True
    assert first["source"] == "no answer in time"
    assert second["unanswered"] is True and second["source"] == "no answer earlier in this turn"
    assert len(asked) == 1 and not (tmp_path / "made").exists()
    for result in of(events, "tool_result"):
        # The model reads a plain refusal. With other words it said that the work was done.
        assert result["is_error"] and result["content"] == REFUSED
        assert result["unanswered"] is True
    # A new message may ask again.
    _ = [e async for e in coder.run("Now make it")]
    assert len(asked) == 2


async def test_a_real_refusal_is_told_as_one(tmp_path):
    async def no(_request):
        return TurnedDown()

    coder = agent(tmp_path, [command("true"), DONE], approver=no)
    events = [e async for e in coder.run("Go")]
    (resolved,) = of(events, "permission_resolved")
    assert "unanswered" not in resolved and resolved["source"] == "user"
    (result,) = of(events, "tool_result")
    assert result["content"].startswith("Permission denied by the user.")
    assert "unanswered" not in result


async def test_a_required_check_that_nobody_allowed_in_time_did_not_fail(tmp_path):
    coder = agent(tmp_path, [command("true"), DONE, DONE], approver=nobody([]))
    events = await run(coder, "true")
    # It is not asked for once more either, since nobody is there.
    assert statuses(events) == [["unanswered"]]
    assert events[-1].data["reason"] == "checks_unmet"


def test_the_saved_result_and_the_list_say_it(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.gui.service.APPROVAL_SECONDS", 0.05)
    (tmp_path / "hello.py").write_text("before\n")
    _, app = gui(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        body = {"action": "prompt", "data": {"prompt": "edit hello"}}
        assert client.post(path + "/actions", json=body).status_code == 202
        view = wait_for(
            client,
            identifier,
            lambda view: (
                not view["busy"] and any(e["type"] == "turn_finished" for e in view["events"])
            ),
        )
        (resolved,) = [e["data"] for e in view["events"] if e["type"] == "permission_resolved"]
        assert resolved["unanswered"] is True and not view["pending"]
        assert (tmp_path / "hello.py").read_text() == "before\n"
        # Nobody may have seen it, so the result names the file, unlike after a refusal.
        assert load_report(tmp_path, identifier)["unmade"] == ["hello.py"]
        (row,) = [r for r in client.get("/api/sessions").json() if r["id"] == identifier]
        assert row["summary"]["outcomes"][-1]["status"] == "unanswered"
        assert row["state"] == "interrupted"


def test_a_saved_result_may_hold_an_unanswered_check(tmp_path):
    recorder = VerificationRecorder(tmp_path, "prompt")
    recorder.observe(
        Event("required_checks", {"checks": [{"command": "true", "status": "unanswered"}]})
    )
    save_report(tmp_path, IDENTIFIER, recorder.finish([], "checks_unmet"))
    (check,) = load_report(tmp_path, IDENTIFIER)["required_checks"]
    assert check == {"command": "true", "status": "unanswered"}


async def test_a_helper_and_a_command_of_its_own_say_it_too(tmp_path):
    coder, team = setup(tmp_path)
    coder.approver = nobody([])
    seen = []
    team.emit = seen.append
    with pytest.raises(ToolError, match="Permission denied"):
        await team.action(coder, "run_shell", {"command": "true"})
    (resolved,) = of(seen, "permission_resolved")
    assert resolved["unanswered"] is True and resolved["approved"] is False
    (result,) = of(seen, "tool_result")
    assert result["content"] == REFUSED and result["unanswered"] is True
    assert prepared(coder.tools, "run_shell", command="true").requires_approval
    await coder.tools.close()


async def test_connecting_a_server_says_that_nobody_answered(tmp_path):
    coder, _ = setup(tmp_path)
    coder.approver = nobody([])
    coder.tools.extensions.mcp.configs["data"] = {"command": "server", "args": []}
    seen = []
    with pytest.raises(ToolError, match="Nobody answered in time"):
        async for event in connect_mcp(coder, "data"):
            seen.append(event)
    assert of(seen, "permission_resolved")[0]["unanswered"] is True
    await coder.tools.close()


async def test_an_experiment_records_it_apart_from_a_refusal(tmp_path):
    (tmp_path / "a.txt").write_text("a\n")
    lab = Lab(tmp_path)
    data = {"command": "true", "timeout_seconds": 5, "variants": [{"label": "a"}, {"label": "b"}]}
    result = await lab.run("compare", data, nobody([]))
    assert {row["status"] for row in result["runs"]} == {"unanswered"}
    assert result["status"] == "inconclusive"
    assert outcome("compare", result) == "unanswered"
    refused = {"runs": [{"status": "unanswered"}, {"status": "denied"}]}
    assert outcome("compare", refused) == "denied"


def test_the_plan_does_not_count_it_as_done(tmp_path):
    workbench = Workbench(tmp_path)
    identifier = workbench.start("session", "prompt", {"prompt": "Run a command"})
    step = {"id": "call", "name": "run_shell", "arguments": json.dumps({"command": "check"})}
    workbench.observe(identifier, Event("tool_call", step))
    missed = {"id": "call", "content": REFUSED, "is_error": True, "unanswered": True}
    workbench.observe(identifier, Event("tool_result", missed))
    task = workbench.finish(identifier, {"completion": "complete"})["tasks"][0]
    assert task["activity"][0]["status"] == "unanswered"
    assert task["status"] == "needs_review"
