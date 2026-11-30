"""File suggestions, chat text search, and the longer history window."""

from fastapi.testclient import TestClient

from smok.gui.history import journal_view
from smok.journal import Journal
from smok.types import Event
from tests.test_gui import ORIGIN, login, setup


def journal(root, prompt, reply, title=None):
    record = Journal(root)
    record.write(Event("turn_started", {"prompt": prompt}))
    for piece in reply:
        record.write(Event("text_delta", {"text": piece}))
    record.write(Event("turn_finished", {"reason": "complete"}))
    record.close()
    return record.id


def test_file_suggestions_rank_names_and_respect_ignore_rules(tmp_path):
    (tmp_path / ".gitignore").write_text("build/\n")
    for name in ("src/parser.py", "src/parser_test.py", "docs/parsing.md", "build/parser.o"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    _service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        found = client.get("/api/files", params={"query": "parser"}).json()
        assert found["paths"] == ["src/parser.py", "src/parser_test.py"]
        assert (
            "docs/parsing.md" in client.get("/api/files", params={"query": "pars"}).json()["paths"]
        )
        assert client.get("/api/files", params={"query": "x" * 201}).status_code == 409
        everything = client.get("/api/files").json()["paths"]
        assert "build/parser.o" not in everything and ".smok" not in " ".join(everything)


def test_search_matches_text_split_across_stream_chunks_and_skips_trash(tmp_path):
    first = journal(tmp_path, "Fix the importer", ["The date par", "ser was wrong."])
    second = journal(tmp_path, "Explain the date parser", ["It reads ISO strings."])
    hidden = journal(tmp_path, "Old date parser notes", ["nothing"])
    service, app = setup(tmp_path)
    service.trash.set(hidden, True)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        found = client.get("/api/sessions/search", params={"query": "DATE PARSER"}).json()
        assert found["complete"] is True
        assert {row["id"] for row in found["results"]} == {first, second}
        by_id = {row["id"]: row for row in found["results"]}
        assert by_id[first]["matches"][0]["role"] == "assistant"
        assert "date parser was wrong" in by_id[first]["matches"][0]["text"]
        assert by_id[second]["matches"][0]["role"] == "user"
        assert client.get("/api/sessions/search", params={"query": "x"}).status_code == 409
        assert client.get("/api/sessions/search", params={"query": "absent text"}).json() == {
            "results": [],
            "complete": True,
        }


def test_history_endpoint_returns_more_than_the_live_window(tmp_path):
    record = Journal(tmp_path)
    for index in range(700):
        record.write(Event("turn_started", {"prompt": f"message {index}"}))
    record.close()
    assert len(journal_view(tmp_path, record.id)["events"]) == 400
    _service, app = setup(tmp_path)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        page = client.get(f"/api/sessions/{record.id}/history", params={"limit": 600}).json()
        assert len(page["events"]) == 600 and page["more"] is True
        assert page["events"][-1]["data"]["prompt"] == "message 699"
        everything = client.get(f"/api/sessions/{record.id}/history", params={"limit": 6000}).json()
        assert everything["more"] is False
        assert everything["events"][-700]["data"]["prompt"] == "message 0"
