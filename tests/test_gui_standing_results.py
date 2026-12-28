"""A task's label tells where the whole task stands, and a result names what was never made."""

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_loop import DONE, STOP, call

from smok.gui.verification import VerificationRecorder, load_report, standing_results
from smok.types import Event

CHECK = "grep -q good a.txt"


def turn(*calls):
    """One message: each call in a request of its own, then an answer."""
    return [[item, STOP] for item in calls] + [DONE]


def read(path):
    return call("read_file", {"path": path})


def write(path, content):
    return call("write_file", {"path": path, "content": content}, id="w-" + path)


class Task:
    """One task in the app whose model follows a script."""

    def __init__(self, root, *turns):
        script = iter([request for part in turns for request in part])

        class Scripted(Model):
            async def stream(self, system, messages, tools):
                for event in next(script):
                    yield event

        self.root = root
        self.service, app = setup(root, factory=Scripted)
        self.client = TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN})

    def __enter__(self):
        self.client.__enter__()
        login(self.client)
        self.id = self.client.post("/api/sessions", json={}).json()["id"]
        self.path = "/api/sessions/" + self.id
        self.client.patch(self.path, json={"permissions": "full-auto"})
        # Otherwise a message that changed files makes one request more than the script has.
        self.service.owned(self.id).agent.self_check = False
        return self

    def __exit__(self, *details):
        return self.client.__exit__(*details)

    def act(self, action="prompt", **data):
        body = {"action": action, "data": {"prompt": "Go", **data} if action == "prompt" else data}
        assert self.client.post(self.path + "/actions", json=body).status_code == 202
        wait_for(self.client, self.id, lambda view: not view["busy"])
        return self.report()

    def report(self):
        return self.client.get(self.path + "/verification").json()

    @property
    def state(self):
        self.service.signatures.clear()
        rows = self.client.get("/api/sessions").json()
        return next(row["state"] for row in rows if row["id"] == self.id)


def shell(command):
    return call("run_shell", {"command": command}, id="s")


def test_a_question_does_not_hide_that_changes_were_not_checked(tmp_path):
    with Task(tmp_path, turn(write("a.txt", "good\n")), turn(), turn()) as task:
        task.act()
        assert task.state == "unchecked"
        report = task.act()
        assert report["changed_files"] == [] and report["stands"]["changed_files"] == ["a.txt"]
        assert task.state == "unchecked"
        task.act()
        assert task.state == "unchecked"
        assert len(task.report()["standing"]) == 1


def test_a_question_keeps_a_passed_check_only_while_the_files_are_the_same(tmp_path):
    with Task(tmp_path, turn(write("a.txt", "good\n"), shell(CHECK)), turn()) as task:
        task.act(required_checks=[CHECK])
        assert task.state == "checked"
        report = task.act()
        assert task.state == "checked"
        assert report["stands"]["required_checks"] == [{"command": CHECK, "status": "passed"}]
        (tmp_path / "a.txt").write_text("good, but changed later\n")
        assert task.state == "stale"
        assert task.report()["stands"]["required_checks"][0]["status"] == "stale"
    # The list says the same after a restart, before anyone opens the task.
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert client.get("/api/sessions").json()[0]["state"] == "stale"


def test_undoing_one_message_goes_back_to_what_the_one_before_it_showed(tmp_path):
    turns = (
        turn(write("a.txt", "good\n"), shell(CHECK)),
        turn(write("b.txt", "more\n")),
    )
    with Task(tmp_path, *turns) as task:
        task.act(required_checks=[CHECK])
        task.act()
        assert task.state == "unchecked"
        report = task.act("undo")
        # The files are again exactly those the check passed on.
        assert report["changed_files"] == ["b.txt"] and task.state == "checked"
        report = task.act("undo")
        assert report["changed_files"] == ["a.txt"] and "stands" not in report
        assert task.state == "undone"


def test_only_a_task_without_changes_of_its_own_is_just_answered(tmp_path):
    with Task(tmp_path, turn(read("a.txt")), turn()) as task:
        (tmp_path / "a.txt").write_text("good\n")
        task.act()
        assert "standing" not in task.act() and task.state == "answered"


def test_a_stopped_or_failed_message_keeps_what_was_there_before(tmp_path):
    with Task(tmp_path, turn(write("a.txt", "good\n")), [], turn()) as task:
        task.act()
        session = task.service.owned(task.id)
        assert standing_results(session.verification)[0]["changed_files"] == ["a.txt"]
        # What is on disk while a message is worked on, in case Smok ends with it.
        saved = []
        perform = session.perform

        async def look(*args):
            saved.append(load_report(tmp_path, task.id))
            return await perform(*args)

        session.perform = look
        task.act()
        assert saved[0]["completion"] == "interrupted_or_running"
        assert saved[0]["standing"][0]["changed_files"] == ["a.txt"]
        assert task.state == "unchecked"


def test_a_change_that_was_refused_is_named_even_when_the_model_says_it_was_made(tmp_path):
    (tmp_path / "test_a.py").write_text("old\n")
    (tmp_path / "a.txt").write_text("bad\n")
    refused = write("test_a.py", "new\n")  # never read, so it may not be overwritten
    turns = (
        turn(refused, refused, read("a.txt"), write("a.txt", "good\n"), shell(CHECK)),
        turn(refused),
        turn(read("test_a.py"), refused),
    )
    with Task(tmp_path, *turns) as task:
        report = task.act(required_checks=[CHECK])
        assert report["changed_files"] == ["a.txt"] and report["unmade"] == ["test_a.py"]
        # What was asked for did pass, so that stays true beside the warning.
        assert task.state == "checked"
        report = task.act()
        assert report["unmade"] == ["test_a.py"] and "stands" not in report
        # Nothing at all came of this message, whatever it says.
        assert task.state == "interrupted"
        report = task.act()
        assert report["changed_files"] == ["test_a.py"] and "unmade" not in report


@pytest.mark.parametrize(
    "arguments,unmade",
    [
        ({"path": "a.txt", "content": "good\n"}, []),
        ({"path": "a.txt", "content": "other\n"}, ["a.txt"]),
        ({"path": "./x/../a.txt", "content": "other\n"}, ["a.txt"]),
        # The edit was made before, and only repeating it failed.
        ({"path": "a.txt", "old_text": "bad", "new_text": "good"}, []),
        ({"path": "a.txt", "old_text": "bad", "new_text": ""}, []),
        ({"path": "a.txt", "old_text": "good", "new_text": ""}, ["a.txt"]),
        ({"path": "gone.txt", "old_text": "a", "new_text": "b"}, ["gone.txt"]),
        ({"path": "../a.txt", "content": "good\n"}, ["../a.txt"]),
        ({"path": 3, "content": "good\n"}, []),
        ({"content": "good\n"}, []),
    ],
)
def test_a_failed_change_is_left_out_when_the_file_has_the_text_anyway(tmp_path, arguments, unmade):
    (tmp_path / "a.txt").write_text("good\n")
    name = "write_file" if "content" in arguments else "edit_file"
    recorder = VerificationRecorder(tmp_path, "prompt")
    recorder.observe(call(name, arguments))
    recorder.observe(Event("tool_result", {"id": "c1", "name": name, "is_error": True}))
    assert recorder.finish([], "complete").get("unmade", []) == unmade


def test_a_plan_that_tried_to_write_is_still_a_finished_plan(tmp_path):
    with Task(tmp_path, turn(write("a.txt", "good\n"))) as task:
        task.client.patch(task.path, json={"mode": "plan"})
        assert "unmade" not in task.act() and task.state == "answered"
    assert not (tmp_path / "a.txt").exists()


def test_what_the_person_turned_down_and_what_a_helper_tried_are_left_out(tmp_path):
    recorder = VerificationRecorder(tmp_path, "prompt")
    failed = {"id": "c1", "name": "write_file", "is_error": True}
    recorder.observe(call("write_file", {"path": "a.txt", "content": "x"}))
    recorder.observe(Event("permission_resolved", {"id": "c1", "approved": False}))
    recorder.observe(Event("tool_result", failed))
    for extra in ({"worker": "one"}, {"workspace": "/elsewhere"}):
        tried = call("write_file", {"path": "b.txt", "content": "x"})
        recorder.observe(Event("tool_call", {**tried.data, **extra}))
        recorder.observe(Event("tool_result", {**failed, **extra}))
    recorder.observe(Event("tool_call", {"id": "c2", "name": "write_file", "arguments": "{"}))
    recorder.observe(Event("tool_result", {**failed, "id": "c2"}))
    assert "unmade" not in recorder.finish([], "complete")
