"""Session listing reads small sidecars; journals are parsed only where a sidecar is behind."""

import json
import os
from datetime import UTC, datetime

import pytest
from test_phase3_sessions import create_agent
from test_phase5_team import setup

import smok.journal as journal_module
from smok.journal import SCHEMA_VERSION, Journal, index_path
from smok.types import Event


def legacy_row(path):
    """The listing as it was computed before sidecars: a full parse of the journal."""
    header, state, _ = Journal.read(path)
    return {
        "id": path.stem,
        "model": state.get("model") if state else None,
        "resumable": header.get("schema_version") in {2, SCHEMA_VERSION} and state is not None,
        "turns": state.get("turns", 0) if state else 0,
        "updated": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
    }


def listed(root):
    return {row["id"]: row for row in Journal.list(root)}


@pytest.fixture
def reads(monkeypatch):
    """Offsets at which a journal was opened for parsing, in order."""
    offsets, original = [], Journal.records

    def records(path, *, strict=False, offset=0):
        offsets.append(offset)
        return original(path, strict=strict, offset=offset)

    monkeypatch.setattr(Journal, "records", staticmethod(records))
    return offsets


def session(root, prompt=None, turns=0, close=True):
    journal = Journal(root)
    state = create_agent(root, []).state()
    state["turns"] = turns
    if prompt:
        journal.write(Event("turn_started", {"prompt": prompt, "internal": False}))
    journal.save(state)
    journal.write(Event("turn_finished", {"reason": "complete"}))
    if close:
        journal.close()
    return journal


def test_closed_sessions_are_listed_without_parsing_any_journal(tmp_path, reads):
    journals = [session(tmp_path, f"Request {n}", turns=n) for n in range(1, 4)]
    empty = Journal(tmp_path)
    empty.close()
    rows = listed(tmp_path)
    assert reads == []
    assert len(rows) == 4 and not rows[empty.id]["resumable"]
    for number, journal in enumerate(journals, 1):
        row = rows[journal.id]
        assert row.items() >= legacy_row(journal.path).items()
        assert row["title"] == f"Request {number}" and row["turns"] == number
        assert row["resumable"] and not row["worker"]
        assert index_path(journal.path).stat().st_size < 1000
    reads.clear()  # legacy_row parsed the journals for the comparison above
    assert Journal.latest(tmp_path) in {journal.id for journal in journals}
    assert reads == []


def test_missing_or_damaged_sidecar_is_rebuilt_once_from_the_journal(tmp_path, reads):
    journal = session(tmp_path, "Old session", turns=2)
    expected = listed(tmp_path)[journal.id]
    sidecar = index_path(journal.path)
    for damage in (
        sidecar.unlink,
        lambda: sidecar.write_text("not json"),
        lambda: sidecar.write_text(json.dumps({"version": 99})),
        lambda: sidecar.write_text(json.dumps(json.loads(sidecar.read_text()) | {"size": "1"})),
    ):
        damage()
        reads.clear()
        assert listed(tmp_path)[journal.id] == expected
        assert reads == [0]  # one full parse, from the first record
        assert listed(tmp_path)[journal.id] == expected and reads == [0]
    # A sidecar is never followed out of the sessions directory.
    sidecar.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    sidecar.symlink_to(outside)
    assert listed(tmp_path)[journal.id] == expected
    assert not sidecar.is_symlink() and outside.read_text() == "{}"


def test_open_session_is_caught_up_from_the_sidecar_not_reparsed(tmp_path, reads):
    journal = Journal(tmp_path)
    state = create_agent(tmp_path, []).state()
    journal.save(state)  # sidecar now covers everything written so far
    covered = journal.path.stat().st_size
    journal.write(Event("turn_started", {"prompt": "Appended after the save"}))
    state["turns"], state["model"] = 5, "later/model"
    journal.write(Event("session_state", state))  # as a crashed process would leave it
    row = listed(tmp_path)[journal.id]
    assert reads == [covered]  # only the records after the sidecar were read
    assert row["title"] == "Appended after the save" and row["turns"] == 5
    assert listed(tmp_path)[journal.id] == row and reads == [covered]
    assert row.items() >= legacy_row(journal.path).items()
    # An incomplete last record (crash mid-write) is ignored, exactly as a resume would.
    with journal.path.open("ab") as stream:
        stream.write(b'{"type":"session_state","data":{"turns":99')
    assert listed(tmp_path)[journal.id].items() >= legacy_row(journal.path).items()
    assert listed(tmp_path)[journal.id]["turns"] == 5
    journal.close()


def test_replaced_journal_content_is_not_trusted_from_a_stale_sidecar(tmp_path, reads):
    journal = session(tmp_path, "Mine", turns=1)
    assert listed(tmp_path)[journal.id]["title"] == "Mine"
    lines = journal.path.read_text().splitlines()
    header = json.loads(lines[0])
    # Same inode and a larger file, but a different session: not an append.
    header["data"]["workspace"] = "/unrelated/" + "x" * 500
    journal.path.write_text("\n".join([json.dumps(header), *lines[1:]]) + "\n")
    reads.clear()
    assert Journal.list(tmp_path) == [] and reads == [0]
    # Changed timestamps alone (a restore, a touch) cost a prefix check, not a parse.
    other = session(tmp_path, "Other", turns=3)
    expected = listed(tmp_path)[other.id]
    stamp = other.path.stat().st_mtime - 3600
    os.utime(other.path, (stamp, stamp))
    reads.clear()
    row = listed(tmp_path)[other.id]
    assert {k: v for k, v in row.items() if k != "updated"} == {
        k: v for k, v in expected.items() if k != "updated"
    }
    assert reads == [other.path.stat().st_size]
    assert row["updated"] == legacy_row(other.path)["updated"] != expected["updated"]


def test_resume_and_rotation_keep_the_sidecar_current(tmp_path, monkeypatch, reads):
    first = session(tmp_path, "Resumed later", turns=1)
    resumed = Journal(tmp_path, resume=first.id)
    state = dict(resumed.loaded, turns=2)
    resumed.save(state)
    resumed.close()
    reads.clear()
    row = listed(tmp_path)[first.id]
    assert reads == [] and row["turns"] == 2 and row["title"] == "Resumed later"

    monkeypatch.setattr(journal_module, "MAX_SESSION", 10_000)
    rotated = Journal(tmp_path)
    rotated.save(create_agent(tmp_path, []).state())
    rotated.write(Event("turn_started", {"prompt": "Original title"}))
    for number in range(80):
        rotated.write(Event("text_delta", {"text": f"{number}: " + "x" * 300}))
    assert list(rotated.path.parent.glob(rotated.id + ".part-*.jsonl"))
    rotated.close()
    reads.clear()
    row = listed(tmp_path)[rotated.id]
    assert reads == [] and row["title"] == "Original title" and row["resumable"]
    assert row.items() >= legacy_row(rotated.path).items()
    index_path(rotated.path).unlink()
    assert listed(tmp_path)[rotated.id] == row  # a rebuild from the new segment agrees


def test_listing_still_works_when_sidecars_cannot_be_written(tmp_path, monkeypatch):
    journal = session(tmp_path, "Read-only state", turns=4)
    index_path(journal.path).unlink()

    def refuse(path, entry):
        raise PermissionError("read-only state directory")

    monkeypatch.setattr(journal_module, "save_index", refuse)
    row = listed(tmp_path)[journal.id]
    assert row["title"] == "Read-only state" and row["turns"] == 4
    assert not index_path(journal.path).exists()
    # Writers are unaffected too: the journal is the durable record.
    other = session(tmp_path, "Still saved", turns=1)
    assert Journal.read(other.path)[1]["turns"] == 1


def test_invalid_resume_does_not_write_a_sidecar_for_the_foreign_journal(tmp_path):
    journal = session(tmp_path, "Foreign", turns=1)
    index_path(journal.path).unlink()
    header, *rest = journal.path.read_text().splitlines()
    data = json.loads(header)
    data["data"]["workspace"] = "/unrelated"
    journal.path.write_text("\n".join([json.dumps(data), *rest]) + "\n")
    with pytest.raises(ValueError, match="different workspace"):
        Journal(tmp_path, resume=journal.id)
    assert not index_path(journal.path).exists()
    assert Journal.list(tmp_path) == []


async def test_read_only_worker_sessions_are_marked_in_the_listing(tmp_path):
    agent, team = setup(tmp_path)
    agent.journal = Journal(tmp_path)
    agent.journal.write(Event("turn_started", {"prompt": "Ask the team", "internal": False}))
    agent.save()
    report = json.loads(
        await team.execute("delegate", {"tasks": [{"task": "Find A", "role": "explore"}]})
    )
    worker = report["workers"][0]["session"]
    agent.journal.close()
    rows = listed(tmp_path)
    assert set(rows) == {agent.journal.id, worker}
    assert rows[worker]["worker"] and rows[worker]["title"] is None
    assert (
        not rows[agent.journal.id]["worker"] and rows[agent.journal.id]["title"] == "Ask the team"
    )
    # The flag is derived from the journal itself, so it survives a lost sidecar and a resume.
    index_path(agent.journal.path.with_name(worker + ".jsonl")).unlink()
    assert listed(tmp_path)[worker]["worker"]
    Journal(tmp_path, resume=worker).close()
    assert listed(tmp_path)[worker]["worker"]
    # A session nobody has used yet is not mistaken for a worker's.
    unused = Journal(tmp_path)
    unused.close()
    assert not listed(tmp_path)[unused.id]["worker"]
    await agent.tools.close()


def test_listing_returns_the_newest_hundred(tmp_path, reads):
    directory = tmp_path / ".smok" / "sessions"
    template = session(tmp_path, "Template", turns=1)
    lines = template.path.read_text()
    for number in range(104):
        identifier = f"20260101T0000{number // 60:02d}Z-{number:08x}"
        path = directory / f"{identifier}.jsonl"
        path.write_text(lines.replace(template.id, identifier))
        os.utime(path, (1_700_000_000 + number, 1_700_000_000 + number))
    rows = Journal.list(tmp_path)
    assert len(rows) == 100 and rows[0]["id"] == template.id
    assert [row["id"][-8:] for row in rows[1:4]] == ["00000067", "00000066", "00000065"]
    # Only the listed sessions were parsed; the five oldest were never opened.
    assert len(reads) == 99
    reads.clear()
    assert len(Journal.list(tmp_path)) == 100 and reads == []
