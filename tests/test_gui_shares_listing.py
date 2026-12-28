"""One damaged or expired share file must not hide the valid ones."""

import json
import time

from fastapi.testclient import TestClient

from smok.state import state_path
from tests.test_gui import ORIGIN, login, setup


def test_listing_skips_damaged_files_and_removes_expired_snapshots(tmp_path):
    _service, app = setup(tmp_path)
    directory = state_path(tmp_path, "shares")
    directory.mkdir(parents=True, exist_ok=True)

    def write(key, value):
        (directory / (key + ".json")).write_text(value)

    write("a" * 32, json.dumps({"title": "Valid", "expires": time.time() + 600}))
    write("b" * 32, "{not json")
    write("c" * 32, json.dumps({"title": "Old", "expires": time.time() - 5}))
    write("d" * 32, json.dumps({"expires": "soon"}))
    write("stray", "{}")
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        response = client.get("/api/shares")
        assert response.status_code == 200
        assert [row["title"] for row in response.json()] == ["Valid"]
    assert not (directory / ("c" * 32 + ".json")).exists()
    assert (directory / ("b" * 32 + ".json")).exists()
