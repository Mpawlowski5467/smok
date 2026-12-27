"""Reversible chat visibility and factual, bounded sidebar previews."""

import asyncio
import fcntl
import json
import os

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup, wait_for

from smok.gui.history import SessionTrash, plain, session_projection
from smok.gui.service import Service
from smok.journal import Journal
from smok.state import state_path
from smok.types import Event


def test_trash_restore_keeps_journal_history_and_release_semantics(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.post(
            path + "/actions", json={"action": "prompt", "data": {"prompt": "Remember this chat."}}
        )
        before = wait_for(client, identifier, lambda row: not row["busy"])
        journal = state_path(tmp_path, "sessions", identifier + ".jsonl")
        raw = journal.read_bytes()
        response = client.post(path + "/trash", json={})
        assert response.status_code == 200, response.text
        assert response.json()["trashed"] and response.json()["trashed_at"]
        assert identifier not in service.sessions
        assert journal.read_bytes() == raw
        assert client.get("/api/sessions").json() == []
        trashed = client.get("/api/sessions/trash").json()
        assert [row["id"] for row in trashed] == [identifier]
        assert trashed[0]["summary"]["request"] == "Remember this chat."
        assert trashed[0]["summary"]["reply"] == "The workspace is ready."
        assert client.get("/api/bootstrap").json()["sessions"] == []
        assert client.post("/api/sessions", json={"resume": identifier}).status_code == 409
        assert identifier in SessionTrash(tmp_path).read()
        assert client.post(path + "/restore", json={}).status_code == 200
        assert client.get("/api/sessions/trash").json() == []
        assert client.get("/api/sessions").json()[0]["id"] == identifier
        assert journal.read_bytes() == raw
        resumed = client.post("/api/sessions", json={"resume": identifier}).json()
        assert resumed["state"]["messages"] == before["state"]["messages"]
        assert client.delete(path).status_code == 200
        assert client.get("/api/sessions").json()[0]["id"] == identifier
        assert not SessionTrash(tmp_path).read()


def test_rejected_busy_trash_preserves_ownership_and_pending_approval(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": "edit hello"}})
        before = wait_for(client, identifier, lambda row: bool(row["pending"]))
        response = client.post(path + "/trash", json={})
        assert response.status_code == 409 and "Stop" in response.text
        after = client.get(path).json()
        assert after["owned"] and after["busy"] and after["pending"] == before["pending"]
        assert identifier in service.sessions and not service.trash.read()
        assert (tmp_path / "hello.py").read_text() == "before\n"
        assert client.post(path + "/stop", json={}).status_code == 200
        assert client.post(path + "/trash", json={}).status_code == 200


def test_trash_rejects_live_background_process_without_closing_session(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]

        async def install_job():
            task = asyncio.create_task(asyncio.sleep(60))
            service.sessions[identifier].agent.tools.jobs.jobs["fixture"] = {"task": task}

        async def remove_job():
            task = service.sessions[identifier].agent.tools.jobs.jobs.pop("fixture")["task"]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        client.portal.call(install_job)
        try:
            response = client.post(f"/api/sessions/{identifier}/trash", json={})
            assert response.status_code == 409 and "background" in response.text
            assert identifier in service.sessions and not service.trash.read()
        finally:
            client.portal.call(remove_job)


@pytest.mark.parametrize("legacy_inode_only", [False, True])
def test_trash_refuses_an_external_writer_lock(tmp_path, legacy_inode_only):
    service, app = setup(tmp_path)
    journal = Journal(tmp_path)
    journal.save({"model": "local/gui-test", "messages": [], "turns": 0})
    identifier, path = journal.id, journal.path
    before = path.read_bytes()
    descriptor = None
    if legacy_inode_only:
        journal.close()
        descriptor = os.open(path, os.O_RDONLY)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
            login(client)
            response = client.post(f"/api/sessions/{identifier}/trash", json={})
            assert response.status_code == 409 and "another Smok process" in response.text
            assert path.read_bytes() == before and not service.trash.read()
            assert client.get("/api/sessions").json()[0]["id"] == identifier
    finally:
        if descriptor is not None:
            os.close(descriptor)
        else:
            journal.close()


def test_trash_rejects_invalid_identity_branch_and_workspace_without_mutating(tmp_path):
    service, app = setup(tmp_path)
    journal = Journal(tmp_path)
    identifier, path = journal.id, journal.path
    journal.close()
    original = path.read_bytes()
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        for action in ("trash", "restore"):
            assert client.post(f"/api/sessions/not-an-id/{action}", json={}).status_code == 409
        service.branches[identifier] = "../../another-project"
        assert client.post(f"/api/sessions/{identifier}/trash", json={}).status_code == 409
        del service.branches[identifier]
        header = json.loads(original)
        header["data"]["workspace"] = str(tmp_path / "different")
        path.write_text(json.dumps(header) + "\n")
        wrong_workspace = path.read_bytes()
        assert client.post(f"/api/sessions/{identifier}/trash", json={}).status_code == 409
        assert path.read_bytes() == wrong_workspace and not service.trash.read()


def test_preview_is_bounded_actual_content_and_never_loads_images_or_provider_state(tmp_path):
    journal = Journal(tmp_path)
    journal.save(
        {
            "model": "local/gui-test",
            "turns": 1,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "media_type": "image/png", "blob": "f" * 64},
                        {"type": "provider_state", "text": "PRIVATE-CONTINUATION"},
                    ],
                }
            ],
        }
    )
    journal.write(Event("turn_started", {"prompt": "User request " * 1000}))
    journal.write(Event("text_delta", {"text": "Assistant reply " * 1000}))
    journal.write(
        Event(
            "tool_result", {"name": "run_shell", "content": "PRIVATE-TOOL-OUTPUT", "is_error": True}
        )
    )
    journal.write(
        Event(
            "tool_result",
            {"name": "read_file", "content": "PRIVATE-FILE-CONTENT", "is_error": False},
        )
    )
    journal.write(Event("turn_finished", {"reason": "complete"}))
    identifier = journal.id
    journal.close()
    row = session_projection(tmp_path, identifier)
    summary = row["summary"]
    assert summary["request"].startswith("User request") and len(summary["request"]) <= 321
    assert summary["reply"].startswith("Assistant reply") and len(summary["reply"]) <= 321
    assert summary["outcomes"] == [
        {"tool": "run_shell", "status": "error"},
        {"tool": "read_file", "status": "completed"},
    ]
    assert summary["completion"] == "complete" and "PRIVATE" not in json.dumps(row)
    assert len(json.dumps(row)) < 1500


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (
            "## Done\n\nI changed **two** files:\n\n"
            "- `stock.py`: added *low* stock\n- [docs](docs/a.md)",
            "Done. I changed two files: • stock.py: added low stock • docs",
        ),
        ("```python\nprint(1)\n```\n> Quoted\n\n---\n1. First", "print(1) Quoted 1. First"),
        ("| File | Lines |\n|---|---:|\n| a.py | 3 |", "| File | Lines | | a.py | 3 |"),
        (
            "# **What is left**\n\nNothing.\n\n### Files:\na.py",
            "What is left. Nothing. Files: a.py",
        ),
        # These only look like Markdown.
        (
            "Use `__init__.py` and `*.py`, 2 * 3 * 4, a_b_c.",
            "Use __init__.py and *.py, 2 * 3 * 4, a_b_c.",
        ),
        ("Cut off in the **middle of", "Cut off in the middle of"),
        (None, ""),
    ],
)
def test_an_answer_is_told_without_its_markdown(answer, shown):
    assert " ".join(plain(answer).split()) == shown


def test_preview_tells_a_refusal_from_a_failure_and_drops_markdown(tmp_path):
    journal = Journal(tmp_path)
    journal.write(Event("turn_started", {"prompt": "Keep **this** as typed"}))
    for identifier, name, approved in (("a", "edit_file", False), ("b", "run_shell", True)):
        journal.write(Event("permission_resolved", {"id": identifier, "approved": approved}))
        journal.write(Event("tool_result", {"id": identifier, "name": name, "is_error": True}))
    journal.write(Event("text_delta", {"text": "I left **a.py** as it was."}))
    journal.write(Event("turn_finished", {"reason": "complete"}))
    journal.close()
    summary = session_projection(tmp_path, journal.id)["summary"]
    assert summary["outcomes"] == [
        {"tool": "edit_file", "status": "denied"},
        {"tool": "run_shell", "status": "error"},
    ]
    assert summary["reply"] == "I left a.py as it was."
    assert summary["request"] == "Keep **this** as typed"


def test_a_preview_saved_by_an_earlier_version_is_made_again(tmp_path):
    path, stamp = tmp_path / "a.jsonl", (1, 2)
    row = {"id": "a", "versions": 0}
    Service._save_projection(path, stamp, row)
    assert Service._saved_projection(path, stamp) == row
    saved = path.with_suffix(".preview.json")
    old = json.loads(saved.read_text())
    del old["format"]
    saved.write_text(json.dumps(old))
    assert Service._saved_projection(path, stamp) is None


def test_trash_write_failure_keeps_idle_owned_chat_open(tmp_path, monkeypatch):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]

        def fail(*args):
            raise ValueError("Could not save Trash metadata.")

        monkeypatch.setattr(service.trash, "set", fail)
        response = client.post(f"/api/sessions/{identifier}/trash", json={})
        assert response.status_code == 409
        assert service.sessions[identifier] is session and not session.journal.stream.closed
        assert not service.trash.read()


def test_trash_metadata_lock_conflict_does_not_close_owned_chat(tmp_path):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        lock = os.open(
            state_path(tmp_path, "gui-session-trash.lock"), os.O_RDWR | os.O_CREAT, 0o600
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            response = client.post(f"/api/sessions/{identifier}/trash", json={})
            assert response.status_code == 409 and "another window" in response.text
            assert (
                identifier in service.sessions
                and not service.sessions[identifier].journal.stream.closed
            )
            assert not service.trash.read()
        finally:
            os.close(lock)


def test_branch_trash_keeps_branch_mapping_and_workspace(tmp_path):
    (tmp_path / "hello.py").write_text("before\n")
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = f"/api/sessions/{identifier}"
        client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": "edit hello"}})
        pending = wait_for(client, identifier, lambda row: bool(row["pending"]))
        client.post(
            path + "/approvals",
            json={"request_id": pending["pending"][0]["request_id"], "decision": "allow"},
        )
        wait_for(client, identifier, lambda row: not row["busy"])
        branch = client.post(path + "/branch", json={"checkpoint": 1}).json()
        branch_id = branch["id"]
        root = service.root_for(branch_id)
        raw = state_path(root, "sessions", branch_id + ".jsonl").read_bytes()
        assert client.post(f"/api/sessions/{branch_id}/trash", json={}).status_code == 200
        assert branch_id in service.branches and (root / "hello.py").read_text() == "after\n"
        assert state_path(root, "sessions", branch_id + ".jsonl").read_bytes() == raw
        assert client.get("/api/sessions/trash").json()[0]["branch"]
        assert client.post(f"/api/sessions/{branch_id}/restore", json={}).status_code == 200
        resumed = client.post("/api/sessions", json={"resume": branch_id}).json()
        assert (
            resumed["workspace"] == str(root)
            and resumed["state"]["messages"] == branch["state"]["messages"]
        )
