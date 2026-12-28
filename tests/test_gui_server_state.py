"""Worker threads receive snapshots; periodic status updates stay cheap; close is safe."""

import threading

import pytest
from fastapi.testclient import TestClient

from smok.checkpoints import Checkpoints
from tests.test_gui import ORIGIN, login, setup


def test_listing_scans_in_a_thread_from_a_snapshot_of_live_state(tmp_path):
    service, app = setup(tmp_path)
    seen = {}
    original = service._scan_sessions

    def scan(branches, sessions, waiting, trashed):
        seen["thread"] = threading.current_thread()
        seen["shared"] = branches is service.branches or sessions is service.sessions
        return original(branches, sessions, waiting, trashed)

    service._scan_sessions = scan
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        rows = client.get("/api/sessions").json()
        assert [row["id"] for row in rows] == [identifier] and rows[0]["owned"] is True
        assert seen["thread"] is not threading.main_thread() and seen["shared"] is False
        # The synchronous form used by the CLI and tests returns the same rows.
        assert [row["id"] for row in service.listing()] == [identifier]
        verification = client.get(f"/api/sessions/{identifier}/verification")
        assert verification.status_code == 200 and verification.json()["busy"] is False


def test_status_updates_omit_the_conversation_and_reuse_previews(tmp_path, monkeypatch):
    service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        session = service.sessions[identifier]
        full = session.view()
        assert "events" in full and "messages" in full["state"]
        status = session.view(metadata=True)
        assert "events" not in status and "messages" not in status["state"]
        assert status["estimates"] == full["estimates"] and status["context"] == full["context"]

        reports, lists = [], []
        report, listing = session.agent.context_report, Checkpoints.list
        monkeypatch.setattr(
            session.agent, "context_report", lambda *a, **k: reports.append(1) or report(*a, **k)
        )
        monkeypatch.setattr(Checkpoints, "list", lambda self: lists.append(1) or listing(self))
        session.invalidate_previews()
        service.checkpoint_cache.clear()
        for _ in range(5):
            session.view(metadata=True)
        models = len(service.config.profiles())
        # One context report for the panel plus one per profile's cost preview, once.
        assert len(reports) == 1 + models and len(lists) == 1
        session.invalidate_previews()
        session.view(metadata=True)
        assert len(reports) == 2 * (1 + models)


async def test_close_is_idempotent_and_closes_every_session(tmp_path):
    service, _app = setup(tmp_path)
    first, second = service.open(), service.open()
    closed = []

    async def broken():
        closed.append("first")
        raise RuntimeError("language server refused to stop")

    original = second.close

    async def tracked():
        closed.append("second")
        await original()

    first.close, second.close = broken, tracked
    with pytest.raises(RuntimeError, match="refused to stop"):
        await service.close()
    assert closed == ["first", "second"]
    await service.close()  # a second call (launcher after lifespan) does nothing
    assert closed == ["first", "second"]
    first.journal.close()


def test_sidebar_previews_survive_a_restart_and_follow_journal_changes(tmp_path, monkeypatch):
    from smok.gui import service as module
    from smok.journal import Journal
    from smok.types import Event

    record = Journal(tmp_path)
    record.write(Event("turn_started", {"prompt": "First question"}))
    record.save({"version": 1, "messages": [], "turns": 1, "model": "local/x"})
    record.close()
    first, _app = setup(tmp_path)
    assert first.listing()[0]["summary"]["request"] == "First question"

    # A new process has an empty in-memory cache but must not re-read the journal.
    calls = []
    original = module.session_projection
    monkeypatch.setattr(module, "session_projection", lambda *a: calls.append(a) or original(*a))
    second, _app = setup(tmp_path)
    assert second.listing()[0]["summary"]["request"] == "First question" and calls == []

    # Changed journal bytes invalidate the saved preview.
    resumed = Journal(tmp_path, resume=record.id)
    resumed.write(Event("turn_started", {"prompt": "Second question"}))
    resumed.close()
    assert second.listing()[0]["summary"]["request"] == "Second question" and len(calls) == 1


def test_continue_never_resumes_a_worker_session(tmp_path):
    from smok.journal import Journal
    from smok.types import Event

    def session(prompt, *, internal):
        record = Journal(tmp_path)
        record.write(Event("turn_started", {"prompt": prompt, "internal": internal}))
        record.save({"version": 1, "messages": [], "turns": 1, "model": "local/x"})
        record.close()
        return record.id

    mine = session("My question", internal=False)
    session("Find A", internal=True)  # a read-only worker's own session, written later
    assert Journal.latest(tmp_path) == mine


def test_worker_sessions_are_not_listed_as_chats(tmp_path):
    from smok.journal import Journal
    from smok.types import Event

    def session(prompt, *, internal):
        record = Journal(tmp_path)
        record.write(Event("turn_started", {"prompt": prompt, "internal": internal}))
        record.close()
        return record.id

    mine = session("My question", internal=False)
    session("Find A", internal=True)
    empty = Journal(tmp_path)
    empty.close()
    service, _app = setup(tmp_path)
    assert {row["id"] for row in service.listing()} == {mine, empty.id}
