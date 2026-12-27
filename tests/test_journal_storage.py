import base64
import io
import json
import os

import pytest
from PIL import Image as PillowImage
from test_loop import DONE, STOP, call
from test_phase3_context import SUMMARIZED
from test_phase3_sessions import create_agent

import smok.journal as journal_module
from smok.gui.history import journal_view, share_projection
from smok.images import Image
from smok.journal import Journal
from smok.team.lab import replay_source
from smok.types import Event, Message, Text, messages_to_data


def image_state(root):
    stream = io.BytesIO()
    PillowImage.new("RGB", (100, 100), (220, 70, 20)).save(stream, format="PNG")
    picture = Image("image/png", base64.b64encode(stream.getvalue()).decode())
    state = create_agent(root, []).state()
    state["messages"] = messages_to_data([Message("user", [Text("image request"), picture])])
    return state, picture


def test_journal_deduplicates_images_and_hydrates_resume_and_history(tmp_path):
    state, picture = image_state(tmp_path)
    journal = Journal(tmp_path)
    journal.write(
        Event(
            "turn_started",
            {
                "prompt": "image request",
                "images": [
                    {"type": "image", "media_type": picture.media_type, "data": picture.data}
                ],
            },
        )
    )
    for _ in range(5):
        journal.save(state)
    assert picture.data not in journal.path.read_text()
    blobs = list((tmp_path / ".smok/session-images").glob("*.txt"))
    assert len(blobs) == 1 and blobs[0].read_text() == picture.data
    assert blobs[0].stat().st_mode & 0o777 == 0o600
    assert Journal.read(journal.path)[1] == state
    view = journal_view(tmp_path, journal.id)
    assert view["state"] == state
    assert view["events"][1]["data"]["images"][0]["data"] == picture.data
    assert picture.data not in json.dumps(share_projection(view))
    journal.close()
    resumed = Journal(tmp_path, resume=journal.id)
    assert resumed.loaded == state
    resumed.close()


def test_rotated_session_keeps_state_title_lock_and_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 10_000)
    journal = Journal(tmp_path)
    state, _ = image_state(tmp_path)
    journal.save(state)
    journal.write(Event("turn_started", {"prompt": "Original title"}))
    for i in range(80):
        journal.write(Event("text_delta", {"text": f"{i}: " + "x" * 300}))
    archives = list(journal.path.parent.glob(journal.id + ".part-*.jsonl"))
    assert archives and all(path.stat().st_size <= 10_000 for path in archives)
    assert Journal.read(journal.path)[1] == state
    assert journal_view(tmp_path, journal.id)["title"] == "Original title"
    assert len(Journal.list(tmp_path)) == 1
    with pytest.raises(ValueError, match="already open"):
        Journal(tmp_path, resume=journal.id)
    journal.close()
    resumed = Journal(tmp_path, resume=journal.id)
    assert resumed.loaded == state
    resumed.close()


async def test_turn_and_handoff_continue_after_journal_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 12_000)
    journal = Journal(tmp_path)
    looks = [[call("grep", {"pattern": f"word {i}"}), STOP] for i in range(8)]
    agent = create_agent(tmp_path, [*looks, DONE, SUMMARIZED], journal)
    events = [event async for event in agent.run("Inspect the workspace")]
    assert events[-1].data["reason"] == "complete"
    assert list(journal.path.parent.glob(journal.id + ".part-*.jsonl"))
    handoff = [event async for event in agent.handoff()]
    assert handoff[-1].type == "handoff_created"
    saved = Journal.read(journal.path)[1]
    assert saved["usage"] == agent.state()["usage"]
    journal.close()


async def test_oversized_state_blocks_paid_handoff_and_context_drop_recovers(tmp_path, monkeypatch):
    journal = Journal(tmp_path)
    agent = create_agent(tmp_path, [SUMMARIZED], journal)
    agent.messages = [
        Message("user", [Text("old context " * 2000)]),
        Message("user", [Text("remaining task")]),
    ]
    agent.save()
    monkeypatch.setattr(journal_module, "MAX_RECORD", 10_000)
    with pytest.raises(ValueError, match="/context.*no generation"):
        _ = [event async for event in agent.handoff()]
    assert agent.usage.requests == 0 and agent.model.histories == []
    agent.context.drop("group:1", agent.messages)
    agent.save()
    events = [event async for event in agent.handoff()]
    assert events[-1].type == "handoff_created" and agent.usage.requests == 1
    journal.close()


async def test_oversized_prompt_does_not_poison_history_or_charge_turn(tmp_path, monkeypatch):
    journal = Journal(tmp_path)
    agent = create_agent(tmp_path, [DONE], journal)
    agent.messages = [Message("user", [Text("earlier request")])]
    agent.save()
    before = agent.state()
    monkeypatch.setattr(journal_module, "MAX_RECORD", 10_000)
    events = [event async for event in agent.run("oversized " * 2000)]
    assert events[-1].data["reason"] == "error"
    assert agent.state() == before and agent.budget.turns == 0
    assert agent.model.histories == []
    events = [event async for event in agent.run("small followup")]
    assert events[-1].data["reason"] == "complete"
    journal.close()


def test_full_legacy_session_migrates_without_losing_inline_images(tmp_path, monkeypatch):
    journal = Journal(tmp_path)
    state, _ = image_state(tmp_path)
    header = {"id": journal.id, "workspace": str(tmp_path), "schema_version": 2}
    journal.close()
    legacy = b"".join(
        Journal._encode(event)
        for event in [
            Event("session_started", header),
            Event("text_delta", {"text": "x" * 6000}),
            Event("session_state", state),
        ]
    )
    journal.path.write_bytes(legacy)
    monkeypatch.setattr(journal_module, "MAX_SESSION", len(legacy))
    resumed = Journal(tmp_path, resume=journal.id)
    assert resumed.loaded == state
    assert Journal.read(resumed.path)[0]["schema_version"] == 3
    assert next(resumed.path.parent.glob(journal.id + ".part-*.jsonl")).read_bytes() == legacy
    resumed.close()


def test_rotation_recovers_if_archive_was_linked_before_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 5000)
    journal = Journal(tmp_path)
    journal.save(create_agent(tmp_path, []).state())
    archive = journal.path.with_name(journal.id + ".part-000000000000.jsonl")
    os.link(journal.path, archive)
    for _ in range(10):
        journal.write(Event("text_delta", {"text": "x" * 500}))
    assert Journal.read(journal.path)[0]["segment"] >= 1
    assert not os.path.samefile(journal.path, archive)
    journal.close()


def test_failed_atomic_rotation_preserves_original_and_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 5000)
    journal = Journal(tmp_path)
    journal.save(create_agent(tmp_path, []).state())
    journal.write(Event("text_delta", {"text": "x" * 3000}))
    original = journal.path.read_bytes()
    replace = os.replace

    def fail_replace(source, destination):
        if destination == journal.path:
            raise OSError("injected replacement failure")
        replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="injected"):
        journal.write(Event("text_delta", {"text": "x" * 1500}))
    assert journal.path.read_bytes() == original
    with pytest.raises(ValueError, match="already open"):
        Journal(tmp_path, resume=journal.id)
    monkeypatch.setattr(os, "replace", replace)
    journal.write(Event("text_delta", {"text": "x" * 1500}))
    assert Journal.read(journal.path)[0]["segment"] == 1
    journal.close()


def test_replay_reads_all_rotated_tasks_and_refuses_missing_segments(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 5000)
    journal = Journal(tmp_path)
    journal.save(create_agent(tmp_path, []).state())
    journal.write(Event("replay_snapshot", {"commit": "a" * 40}))
    journal.write(Event("turn_started", {"prompt": "First task"}))
    for _ in range(20):
        journal.write(Event("text_delta", {"text": "x" * 500}))
    journal.write(Event("turn_started", {"prompt": "Second task"}))
    tasks, baseline, _ = replay_source(tmp_path, journal.id)
    assert tasks == ["First task", "Second task"] and baseline == "a" * 40
    archive = min(journal.path.parent.glob(journal.id + ".part-*.jsonl"))
    archive.unlink()
    with pytest.raises(ValueError, match="archive is incomplete"):
        replay_source(tmp_path, journal.id)
    journal.close()


@pytest.mark.parametrize("damage", ["swapped", "empty", "truncated", "foreign", "schema"])
def test_replay_rejects_misidentified_or_incomplete_archives(tmp_path, monkeypatch, damage):
    monkeypatch.setattr(journal_module, "MAX_SESSION", 3000)
    journal = Journal(tmp_path)
    journal.save(create_agent(tmp_path, []).state())
    journal.write(Event("replay_snapshot", {"commit": "a" * 40}))
    for i in range(8):
        journal.write(Event("turn_started", {"prompt": f"Task {i}"}))
        journal.write(Event("text_delta", {"text": "x" * 1500}))
    journal.close()
    archives = sorted(journal.path.parent.glob(journal.id + ".part-*.jsonl"))
    first = archives[0].read_bytes()
    if damage == "swapped":
        archives[0].write_bytes(archives[1].read_bytes())
        archives[1].write_bytes(first)
    elif damage == "empty":
        archives[0].write_bytes(b"")
    elif damage == "truncated":
        archives[0].write_bytes(first[:-3])
    else:
        lines = first.splitlines(keepends=True)
        header = json.loads(lines[0])
        header["data"]["id" if damage == "foreign" else "schema_version"] = (
            "wrong" if damage == "foreign" else 0
        )
        lines[0] = (json.dumps(header) + "\n").encode()
        archives[0].write_bytes(b"".join(lines))
    with pytest.raises(ValueError, match="archive|Archived"):
        replay_source(tmp_path, journal.id)


@pytest.mark.parametrize("damage", ["contents", "symlink", "missing"])
def test_damaged_or_redirected_image_blob_fails_resume(tmp_path, damage):
    journal = Journal(tmp_path)
    state, _ = image_state(tmp_path)
    journal.save(state)
    journal.close()
    blob = next((tmp_path / ".smok/session-images").glob("*.txt"))
    if damage == "contents":
        blob.write_text("damaged")
    else:
        blob.unlink()
        if damage == "symlink":
            blob.symlink_to(tmp_path / "outside")
    with pytest.raises((ValueError, FileNotFoundError)):
        Journal(tmp_path, resume=journal.id)
