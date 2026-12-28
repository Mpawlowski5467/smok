"""A model that repeats a call nothing can come of is asked for its answer instead."""

import pytest
from test_loop import DONE, STOP, agent, call

from smok.permissions import TurnedDown
from smok.repeats import AFTER, LAST, Repeats
from smok.types import Event, Text, ToolCall, ToolResult

NOWHERE = {"path": "a.py", "old_text": "not there", "new_text": "new"}
READ = [call("read_file", {"path": "a.py"}, "read"), STOP]
ANSWER = [
    Event("text_delta", {"text": "Nothing is changed yet."}),
    Event("stop", {"reason": "stop"}),
]


def edit(number, **changes):
    return [call("edit_file", {**NOWHERE, **changes}, f"edit{number}"), STOP]


async def run(coder, prompt="Change it"):
    return [event async for event in coder.run(prompt)]


def ending(events):
    assert events[-1].type == "turn_finished"
    return {
        key: value
        for key, value in events[-1].data.items()
        if key in {"reason", "iterations", "call", "times"}
    }


def notes(history):
    """What the harness said to the model by itself in one request."""
    return [
        block.text
        for message in history
        if message.role == "user"
        for block in message.content
        if isinstance(block, Text) and "no further tool" in block.text
    ]


@pytest.fixture
def project(tmp_path):
    (tmp_path / "a.py").write_text("old = 1\n")
    (tmp_path / "b.py").write_text("other = 1\n")
    return tmp_path


async def test_the_answer_comes_in_place_of_more_of_the_same(project):
    turns = [READ, *(edit(i) for i in range(AFTER)), ANSWER, DONE]
    coder = agent(project, turns, max_iterations=40)
    events = await run(coder)
    assert ending(events) == {
        "reason": "stalled",
        "iterations": AFTER + 2,
        "call": f"edit{AFTER - 1}",
        "times": AFTER,
    }
    assert [e.data["text"] for e in events if e.type == "text_delta"] == ["Nothing is changed yet."]
    (note,) = notes(coder.model.histories[-1])
    assert note.startswith(f"Your edit_file call for a.py was refused {AFTER} times, so that")
    assert "Files changed by your edits in this turn: none." in note
    # The next message starts afresh: it does not hold that no tool would run.
    assert coder.messages[-1].content == [Text("Nothing is changed yet.")]
    assert ending(await run(coder, "Go on"))["reason"] == "complete"
    assert not notes(coder.model.histories[-1])


async def test_the_last_call_is_kept_for_the_answer(project):
    turns = [READ, *(edit(i) for i in range(LAST)), ANSWER]
    events = await run(agent(project, turns, max_iterations=LAST + 2))
    assert ending(events)["reason"] == "stalled" and ending(events)["times"] == LAST


async def test_a_step_that_is_not_repeated_may_use_the_last_call(project):
    turns = [READ, *(edit(i, new_text=str(i)) for i in range(LAST + 1))]
    events = await run(agent(project, turns, max_iterations=LAST + 2))
    assert ending(events) == {"reason": "iteration_limit", "iterations": LAST + 2}


async def test_the_model_is_told_which_files_it_changed(project):
    made = [call("edit_file", {"path": "a.py", "old_text": "old", "new_text": "new"}, "ok"), STOP]
    turns = [READ, made, *(edit(i) for i in range(AFTER)), ANSWER]
    coder = agent(project, turns, approver=yes, max_iterations=40)
    assert ending(await run(coder))["reason"] == "stalled"
    (note,) = notes(coder.model.histories[-1])
    assert "Files changed by your edits in this turn: a.py." in note


async def test_it_need_not_be_in_a_row(project):
    other = [call("read_file", {"path": "b.py"}, "other"), STOP]
    turns = [READ, *(turn for i in range(AFTER) for turn in (edit(i), other)), ANSWER]
    events = await run(agent(project, turns, max_iterations=40))
    assert ending(events)["call"] == f"edit{AFTER - 1}"


async def yes(_request):
    return True


CHANGE = [call("edit_file", {"path": "a.py", "old_text": "old", "new_text": "older"}, "ok"), STOP]
COMMAND = [call("run_shell", {"command": "true"}, "ran"), STOP]


@pytest.mark.parametrize(
    ("repeated", "between", "reason"),
    [
        (edit(0), CHANGE, "complete"),
        (READ, CHANGE, "complete"),
        # It may be waiting for what the command does.
        (READ, COMMAND, "complete"),
        # A refused edit does not get better by running the tests in between.
        (edit(0), COMMAND, "stalled"),
    ],
    ids=["edit, change", "read, change", "read, command", "edit, command"],
)
async def test_when_the_count_starts_over(project, repeated, between, reason):
    some = [READ, *[repeated] * (AFTER - 2)]
    turns = [*some, between, *some, ANSWER]
    events = await run(agent(project, turns, approver=yes, max_iterations=40))
    assert ending(events)["reason"] == reason


async def test_a_command_may_be_run_again_and_again(project):
    # Such as one that waits for a server to come up.
    wait = [call("run_shell", {"command": "false"}, "wait"), STOP]
    events = await run(agent(project, [*[wait] * 8, DONE], approver=yes, max_iterations=40))
    assert ending(events)["reason"] == "complete"


async def test_a_file_read_over_and_over_is_stopped(project):
    # The text and the note that it is unchanged take turns.
    coder = agent(project, [READ] * AFTER + [ANSWER], max_iterations=40)
    events = await run(coder)
    assert len({e.data["content"] for e in events if e.type == "tool_result"}) == 2
    assert ending(events)["reason"] == "stalled" and ending(events)["times"] == AFTER


async def test_a_malformed_call_is_stopped_too(project):
    wrong = [Event("tool_call", {"id": "c", "name": "edit_file", "arguments": "[]"}), STOP]
    coder = agent(project, [wrong] * AFTER + [ANSWER], max_iterations=40)
    assert ending(await run(coder))["reason"] == "stalled"
    (note,) = notes(coder.model.histories[-1])
    assert note.startswith(f"You made the same edit_file call {AFTER} times and it changed")


def test_it_may_look_again_but_a_refused_edit_stays_refused():
    repeats = Repeats()
    look = ToolCall("a", "read_file", '{"path": "a.py"}')
    change = ToolCall("b", "edit_file", '{"path": "a.py"}')
    for request in range(LAST):
        repeats.add(look, ToolResult("a", "text"), request)
    assert repeats.stuck(1) == (look, LAST)
    repeats.look_again()
    assert repeats.stuck(1) is None
    for request in range(LAST):
        repeats.add(change, ToolResult("b", "No match.", True), request)
    repeats.look_again()
    assert repeats.stuck(1) == (change, LAST)


async def test_a_log_that_grows_may_be_read_again(project):
    turns = []
    coder = agent(project, turns, max_iterations=40)

    def replies():
        for i in range(AFTER + 3):
            with (project / "a.py").open("a") as log:
                log.write(f"line {i}\n" * 1500)  # long enough to be archived
            yield READ
        yield DONE

    coder.model.turns = replies()
    assert ending(await run(coder))["reason"] == "complete"


async def test_long_results_are_compared_without_their_archive_id(project):
    (project / "a.py").write_text(("line " * 40 + "\n") * 200)
    grep = [call("grep", {"pattern": "line"}, "same"), STOP]
    events = await run(agent(project, [grep] * AFTER + [ANSWER], max_iterations=40))
    texts = {e.data["content"] for e in events if e.type == "tool_result"}
    assert len(texts) == AFTER  # one id each
    assert ending(events)["reason"] == "stalled"


async def test_a_refused_command_is_not_tried_for_ever(project):
    async def no(_request):
        return TurnedDown()

    again = [call("run_shell", {"command": "true"}, "again"), STOP]
    events = await run(agent(project, [again] * AFTER + [ANSWER], approver=no, max_iterations=40))
    assert ending(events)["reason"] == "stalled"


async def test_equal_calls_in_one_reply_count_once(project):
    several = [*(call("read_file", {"path": "a.py"}, f"r{i}") for i in range(AFTER)), STOP]
    events = await run(agent(project, [several, DONE], max_iterations=40))
    assert ending(events)["reason"] == "complete"


async def test_no_tool_runs_in_place_of_the_answer(project):
    write = [
        call("edit_file", {"path": "a.py", "old_text": "old", "new_text": "new"}, "late"),
        STOP,
    ]
    turns = [READ, *(edit(i) for i in range(AFTER)), write]
    coder = agent(project, turns, max_iterations=40)
    events = await run(coder)
    assert ending(events)["reason"] == "stalled"
    assert (project / "a.py").read_text() == "old = 1\n"
    assert not any(e.type == "tool_call" and e.data["id"] == "late" for e in events)
    # Nothing was said, so the conversation ends with the last result, as at the step limit.
    assert coder.messages[-1].role == "user"
