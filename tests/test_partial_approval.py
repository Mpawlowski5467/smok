"""A user can accept only some of the changes in one proposed write."""

import pytest
from fastapi.testclient import TestClient
from test_loop import DONE, STOP, agent, call

from smok.permissions import TurnedDown
from smok.tools.files import ToolError, Workspace
from tests.test_gui import ORIGIN, login, setup

OLD = "".join(f"line {i}\n" for i in range(1, 41))
NEW = (
    OLD.replace("line 3\n", "line three\n")
    .replace("line 20\n", "line twenty\n")
    .replace("line 38\n", "line thirty-eight\n")
)


def workspace(tmp_path):
    (tmp_path / "a.txt").write_text(OLD)
    space = Workspace(tmp_path)
    space.read_file("a.txt")
    return space


def test_selected_hunks_match_the_diff_numbering(tmp_path):
    space = workspace(tmp_path)
    pending = space.prepare_write("a.txt", NEW)
    assert space.hunk_count(pending) == pending.diff.count("\n@@ ") == 3
    middle = space.select_hunks(pending, [1])
    assert middle.content == OLD.replace("line 20\n", "line twenty\n")
    assert "line twenty" in middle.diff and "line three" not in middle.diff
    assert space.select_hunks(pending, [2, 0]).content == NEW.replace("line twenty", "line 20")
    assert space.select_hunks(pending, [0, 1, 2]) is pending
    for bad in ([], [3], [0, 0], ["0"], None, [True]):
        with pytest.raises(ToolError, match="one or more"):
            space.select_hunks(pending, bad)
    created = space.prepare_write("new.txt", "hello\n")
    assert space.hunk_count(created) == 1 and space.select_hunks(created, [0]) is created


def test_accepting_some_changes_keeps_the_lines_far_from_every_change(tmp_path):
    old = "".join(f"line {i}\n" for i in range(1, 61))
    new = old.replace("line 21\n", "first\n").replace("line 41\n", "second\n")
    (tmp_path / "a.txt").write_text(old)
    space = Workspace(tmp_path)
    space.read_file("a.txt")
    pending = space.prepare_write("a.txt", new)
    assert space.select_hunks(pending, [0]).content == old.replace("line 21\n", "first\n")


def test_a_line_without_a_final_newline_keeps_its_own_row(tmp_path):
    (tmp_path / "a.txt").write_text("one\nold")
    space = Workspace(tmp_path)
    space.read_file("a.txt")
    mark = "\\ No newline at end of file\n"
    assert space.prepare_write("a.txt", "one\nnew").diff.endswith(f" one\n-old\n{mark}+new\n{mark}")
    # Only the side that lacks the newline is marked.
    assert space.prepare_write("a.txt", "one\nold\n").diff.endswith(f"-old\n{mark}+old\n")
    # Python also ends a line at a form feed; that is not the end of the file.
    assert "+a\f\n+b\n" in space.prepare_write("b.txt", "a\fb\n").diff


async def test_loop_applies_the_selection_and_tells_the_model(tmp_path):
    (tmp_path / "a.txt").write_text(OLD)

    async def some(_prepared):
        return {"hunks": [0, 2]}

    model_agent = agent(
        tmp_path,
        [
            [call("read_file", {"path": "a.txt"}), STOP],
            [call("write_file", {"path": "a.txt", "content": NEW}), STOP],
            DONE,
        ],
        approver=some,
    )
    events = [e async for e in model_agent.run("Rename the numbers")]
    assert (tmp_path / "a.txt").read_text() == NEW.replace("line twenty", "line 20")
    resolved = next(e for e in events if e.type == "permission_resolved").data
    assert resolved["approved"] is True and "2 of 3" in resolved["source"]
    result = [e.data for e in events if e.type == "tool_result"][-1]
    assert not result["is_error"] and "only 2 of your 3 proposed changes" in result["content"]
    # The model's copy is stale, so an edit now requires a fresh read.
    with pytest.raises(ToolError, match="Read the file"):
        model_agent.tools.workspace.prepare_write("a.txt", "anything\n")


async def test_gui_decision_validates_and_delivers_the_selection(tmp_path):
    (tmp_path / "a.txt").write_text(OLD)
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        session.agent.tools.workspace.read_file("a.txt")
        from smok.types import ToolCall

        prepared = session.agent.tools.prepare(
            ToolCall("w", "write_file", __import__("json").dumps({"path": "a.txt", "content": NEW}))
        )
        import asyncio

        task = asyncio.ensure_future(session.approve(prepared))
        await asyncio.sleep(0)
        key, (_, data) = next(iter(session.pending.items()))
        assert data["hunks"] == 3
        url = f"/api/sessions/{identifier}/approvals"
        bad = client.post(url, json={"request_id": key, "decision": "partial", "hunks": [7]})
        assert bad.status_code == 409 and not task.done()
        good = client.post(url, json={"request_id": key, "decision": "partial", "hunks": [2, 0]})
        assert good.status_code == 200
        assert await task == {"hunks": [0, 2]}


async def test_a_refusal_can_tell_the_model_what_to_do_instead(tmp_path):
    (tmp_path / "a.txt").write_text(OLD)

    async def refuse(_prepared):
        return TurnedDown("Only rename line 3.")

    model_agent = agent(
        tmp_path,
        [
            [call("read_file", {"path": "a.txt"}), STOP],
            [call("write_file", {"path": "a.txt", "content": NEW}), STOP],
            DONE,
        ],
        approver=refuse,
    )
    events = [e async for e in model_agent.run("Rename the numbers")]
    assert (tmp_path / "a.txt").read_text() == OLD
    resolved = next(e for e in events if e.type == "permission_resolved").data
    assert resolved["approved"] is False and resolved["reason"] == "Only rename line 3."
    result = [e.data for e in events if e.type == "tool_result"][-1]
    # Other code recognizes a refusal by how it starts.
    assert result["is_error"] and result["content"].startswith("Permission denied.")
    assert result["content"].endswith("said what to do instead: Only rename line 3.")


async def test_the_model_hears_that_a_person_said_no(tmp_path):
    """Without that it took a plain "Turn it down" for a restriction of its tools."""
    write = [call("write_file", {"path": "a.txt", "content": NEW}), STOP]

    async def refusals(answer):
        async def approver(_prepared):
            return answer

        events = [
            e async for e in agent(tmp_path, [write, write, DONE], approver=approver).run("Go")
        ]
        assert sum(e.type == "permission_requested" for e in events) == 1
        assert not (tmp_path / "a.txt").exists()
        return [e.data["content"] for e in events if e.type == "tool_result"]

    first, again = await refusals(TurnedDown())
    # Other code recognizes a refusal by how it starts.
    assert first.startswith("Permission denied by the user.")
    assert again.startswith("Permission denied by the user, who turned this down already.")
    # Nobody was asked here, or nobody answered, so it does not claim that.
    assert all(text.startswith("Permission denied. ") for text in await refusals(False))


async def test_a_refusal_with_words_never_counts_as_a_yes():
    for refusal in (TurnedDown("No."), TurnedDown()):
        assert not refusal
        assert refusal is not True and refusal != "always" and refusal not in (True, "always")


async def test_gui_takes_words_only_with_a_refusal(tmp_path):
    import asyncio
    import json

    from smok.types import ToolCall

    (tmp_path / "a.txt").write_text(OLD)
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        session.agent.tools.workspace.read_file("a.txt")
        arguments = json.dumps({"path": "a.txt", "content": NEW})
        prepared = session.agent.tools.prepare(ToolCall("w", "write_file", arguments))
        url = f"/api/sessions/{identifier}/approvals"

        async def decide(**body):
            task = asyncio.ensure_future(session.approve(prepared))
            await asyncio.sleep(0)
            key = next(iter(session.pending))
            answer = client.post(url, json={"request_id": key, **body})
            if answer.status_code != 200:
                assert not task.done()
                client.post(url, json={"request_id": key, "decision": "deny"})
            return answer.status_code, await task

        for decision in ("allow", "always", "partial"):
            status, _ = await decide(decision=decision, reason="Not this.", hunks=[0])
            assert status == 409
        assert (await decide(decision="deny", reason="x" * 2001))[0] == 422
        for body in ({}, {"reason": "   "}):
            status, answer = await decide(decision="deny", **body)
            assert status == 200 and isinstance(answer, TurnedDown) and not answer.reason
        status, answer = await decide(decision="deny", reason=" Leave line 20. ")
        assert status == 200 and not answer and answer.reason == "Leave line 20."
