"""The task list says how each task ended, or what it waits for."""

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_gui_required_checks import CHECK, CheckModel, request

from smok.gui import service as service_module
from smok.gui.history import session_projection
from smok.gui.task_state import finished_state, task_state
from smok.journal import Journal
from smok.types import Event

NOW, THEN = "a" * 64, "b" * 64


def facts(*checks, changed=False, undone=False, unmade=False, turned_down=False):
    return {
        "changed": changed,
        "undone": undone,
        "unmade": unmade,
        "turned_down": turned_down,
        "checks": list(checks),
    }


@pytest.mark.parametrize(
    "saved,signature,state",
    [
        (facts(), None, "answered"),
        (facts(changed=True), None, "unchecked"),
        (facts(changed=True, undone=True), None, "undone"),
        (facts(("passed", NOW), changed=True), NOW, "checked"),
        (facts(("passed", NOW), changed=True, unmade=True), NOW, "checked"),
        # It tried to change something and changed nothing.
        (facts(unmade=True), None, "interrupted"),
        (facts(("passed", NOW), unmade=True), NOW, "interrupted"),
        (facts(("failed", None), unmade=True), NOW, "failed"),
        # The person said no and nothing else came of the message.
        (facts(turned_down=True), None, "declined"),
        (facts(("passed", NOW), turned_down=True), NOW, "declined"),
        (facts(("failed", None), turned_down=True), NOW, "failed"),
        (facts(turned_down=True, unmade=True), None, "interrupted"),
        (facts(("passed", NOW), changed=True, turned_down=True), NOW, "checked"),
        (facts(("passed", THEN), changed=True), NOW, "stale"),
        (facts(("passed", NOW), ("passed", THEN)), NOW, "stale"),
        # One that never ran counts for more, as it does in the result itself.
        (facts(("missing", None), ("passed", THEN)), NOW, "unchecked"),
        (facts(("passed", THEN), ("failed", None)), NOW, "failed"),
        (facts(("passed", NOW), ("denied", None)), NOW, "failed"),
        (facts(("passed", NOW), ("missing", None)), NOW, "unchecked"),
        (facts(("unavailable", None)), None, "unchecked"),
        # The files could not be read, which does not say that they changed.
        (facts(("passed", NOW)), None, "unchecked"),
    ],
)
def test_only_a_check_that_passed_on_these_files_counts(saved, signature, state):
    assert finished_state(saved, signature) == state


def row(completion="complete", turns=1, versions=0, request="Do it"):
    return {
        "turns": turns,
        "versions": versions,
        "summary": {"completion": completion, "request": request},
    }


def test_what_needs_the_person_comes_before_everything_else():
    done = facts(changed=True)
    assert task_state(row(), done, None, waiting=True, busy=True) == "waiting"
    assert task_state(row(), done, None, busy=True, question=True) == "working"
    assert task_state(row(), done, None, question=True) == "question"
    assert task_state(row(versions=2), done, None) == "choose"
    assert task_state(row(None, 0, request=""), facts(), None) == "new"
    assert task_state(row("cancelled"), done, None) == "stopped"
    assert task_state(row("running"), done, None) == "interrupted"
    assert task_state(row("checks_unmet"), done, None) == "failed"
    assert task_state(row("no_candidate"), facts(), None) == "failed"
    assert task_state(row("budget_limit"), done, None) == "interrupted"
    assert task_state(row("recipe_step_failed"), done, None) == "error"


def listed(client):
    return {item["id"]: item for item in client.get("/api/sessions").json()}


def test_states_follow_a_real_task_from_start_to_a_later_edit(tmp_path, monkeypatch):
    (tmp_path / "source").write_text("good")
    service, app = setup(tmp_path, factory=CheckModel)
    scans = []
    signature = service_module.file_signature
    monkeypatch.setattr(
        service_module, "file_signature", lambda *args: scans.append(1) or signature(*args)
    )
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = "/api/sessions/" + identifier
        assert listed(client)[identifier]["state"] == "new"
        assert request(client, path, [CHECK]).status_code == 202
        wait_for(client, identifier, lambda view: view["pending"])
        assert listed(client)[identifier]["state"] == "waiting"
        assert not scans  # nothing has passed, so the files need no reading
        pending = client.get(path).json()["pending"][0]
        client.post(
            path + "/approvals", json={"request_id": pending["request_id"], "decision": "allow"}
        )
        wait_for(client, identifier, lambda view: not view["busy"])
        assert listed(client)[identifier]["state"] == "checked"
        assert listed(client)[identifier]["state"] == "checked"
        assert len(scans) == 1  # one reading serves every row, and the next lists too
        (tmp_path / "source").write_text("changed outside Smok, still good")
        service.signatures.clear()  # as after half a minute, or after any action
        assert listed(client)[identifier]["state"] == "stale"
    # Nobody has to open a task again for the list to know how it ended.
    _, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        assert listed(client)[identifier]["state"] == "stale"
        (tmp_path / "source").write_text("good")
        app.state.service.signatures.clear()
        assert listed(client)[identifier]["state"] == "checked"


def test_an_answer_an_edit_and_a_question_are_told_apart(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    service, app = setup(tmp_path, factory=Model)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        ids = [client.post("/api/sessions", json={}).json()["id"] for _ in range(2)]
        for identifier, prompt in zip(ids, ["Say hello", "Please edit hello.py"], strict=True):
            path = "/api/sessions/" + identifier
            client.patch(path, json={"permissions": "full-auto"})
            client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": prompt}})
            wait_for(client, identifier, lambda view: not view["busy"])
        rows = listed(client)
        assert [rows[identifier]["state"] for identifier in ids] == ["answered", "unchecked"]
        task = next(
            item
            for item in service.workbench.snapshot()["tasks"]
            if item.get("session_id") == ids[0]
        )
        decision = service.workbench.mutate(
            "add_decision",
            {
                "title": "Which one?",
                "options": ["A", "B"],
                "task_id": task["id"],
                "source": "model",
            },
        )["decisions"][-1]
        assert listed(client)[ids[0]]["state"] == "question"
        service.workbench.mutate("resolve_decision", {"id": decision["id"], "resolution": "A"})
        assert listed(client)[ids[0]]["state"] == "answered"


def test_a_comparison_waits_until_one_version_is_picked(tmp_path):
    journal = Journal(tmp_path)

    def state():
        return session_projection(tmp_path, journal.id)

    journal.write(
        Event(
            "council_started",
            {"id": "run", "task": "Speed up the import\n\nProject workbench: notes"},
        )
    )
    assert state()["title"] == "Speed up the import"
    assert state()["versions"] == 0 and state()["summary"]["completion"] == "running"
    failed = {"candidate": 1, "check": {"ok": False}}
    report = {"id": "run", "candidates": [{"candidate": 0, "check": {"ok": True}}, failed]}
    journal.write(Event("council_finished", report))
    journal.write(Event("turn_finished", {"reason": "complete"}))
    assert state()["versions"] == 2
    journal.write(Event("candidate_accepted", {"id": "run", "candidate": 0}))
    assert state()["versions"] == 0
    journal.write(Event("council_finished", {"id": "run", "candidates": [failed]}))
    assert state()["versions"] == 0
    journal.write(Event("council_finished", report))
    journal.write(Event("turn_started", {"prompt": "Never mind"}))
    assert state()["versions"] == 0 and state()["title"] == "Speed up the import"
    journal.close()
