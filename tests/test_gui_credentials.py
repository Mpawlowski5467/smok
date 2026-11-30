import json
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup

from smok.gui.config import Configuration
from smok.gui.credentials import secure_backend

KEY = "SMOK_TEST_API_KEY"


class MemoryBackend:
    priority = 5

    def __init__(self):
        self.values = {}
        self.bad_readback = False

    def get_password(self, service, name):
        value = self.values.get((service, name))
        return "wrong-value" if self.bad_readback and value == "file-secret" else value

    def set_password(self, service, name, value):
        self.values[service, name] = value

    def delete_password(self, service, name):
        self.values.pop((service, name))


@pytest.fixture
def backend(monkeypatch):
    memory = type("Keyring", (MemoryBackend,), {"__module__": "keyring.backends.macOS"})()
    monkeypatch.setattr("smok.gui.credentials.secure_backend", lambda expected=None: memory)
    monkeypatch.delenv(KEY, raising=False)
    return memory


def test_explicit_migration_and_future_updates_never_save_plaintext(tmp_path, backend):
    config = Configuration(tmp_path)
    config.update({"secrets": {KEY: "file-secret"}})
    assert json.loads(config.key_path.read_text()) == {KEY: "file-secret"}
    assert not config.credentials.path.exists()
    view = config.migrate_credentials()
    assert view["credential_storage"]["mode"] == "keyring"
    assert config.key_path.read_text().strip() == "{}"
    assert "file-secret" not in config.credentials.path.read_text()
    assert Configuration(tmp_path).saved_keys() == {KEY: "file-secret"}
    config.update({"secrets": {KEY: "replacement-secret"}})
    assert config.saved_keys() == {KEY: "replacement-secret"}
    assert json.loads(config.key_path.read_text()) == {}
    config.update({"secrets": {KEY: None}})
    assert config.saved_keys() == {}
    assert (config.credentials.service, KEY) not in backend.values


def test_failed_readback_keeps_file_and_restores_existing_os_value(tmp_path, backend):
    config = Configuration(tmp_path)
    config.update({"secrets": {KEY: "file-secret"}})
    backend.values[config.credentials.service, KEY] = "previous-os-value"
    backend.bad_readback = True
    with pytest.raises(ValueError, match="retained"):
        config.migrate_credentials()
    assert json.loads(config.key_path.read_text()) == {KEY: "file-secret"}
    assert backend.values[config.credentials.service, KEY] == "previous-os-value"
    assert not config.credentials.path.exists()


def test_failure_clearing_plaintext_rolls_back_os_copies(tmp_path, backend, monkeypatch):
    import smok.gui.config as module

    config = Configuration(tmp_path)
    config.update({"secrets": {KEY: "file-secret"}})
    backend.values["unrelated-app", KEY] = "unrelated-secret"
    original = module.write_json

    def failing_write(path, value):
        if path == config.key_path:
            raise OSError("simulated file failure")
        return original(path, value)

    monkeypatch.setattr(module, "write_json", failing_write)
    with pytest.raises(OSError, match="file failure"):
        config.migrate_credentials()
    assert json.loads(config.key_path.read_text()) == {KEY: "file-secret"}
    assert backend.values == {("unrelated-app", KEY): "unrelated-secret"}
    assert not config.credentials.path.exists()


def test_missing_os_value_never_falls_back_to_a_leftover_plaintext_file(tmp_path, backend):
    config = Configuration(tmp_path)
    config.update({"secrets": {KEY: "file-secret"}})
    config.migrate_credentials()
    config.key_path.write_text(json.dumps({KEY: "leftover-secret"}))
    backend.values.clear()
    with pytest.raises(ValueError, match="fallback is disabled"):
        config.saved_keys()


def test_insecure_and_null_backends_are_rejected(monkeypatch):
    insecure = type("PlaintextKeyring", (), {"__module__": "keyrings.alt.file", "priority": 99})()
    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(get_keyring=lambda: insecure))
    with pytest.raises(ValueError, match="plaintext fallback is disabled"):
        secure_backend()


def test_migration_api_requires_current_revision_and_explicit_request(tmp_path, backend):
    service, app = setup(tmp_path)
    service.config.update({"secrets": {KEY: "file-secret"}})
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        settings = client.get("/api/settings").json()
        assert settings["credential_storage"]["mode"] == "file"
        assert (
            client.post("/api/settings/credentials/migrate", json={"revision": "stale"}).status_code
            == 409
        )
        result = client.post(
            "/api/settings/credentials/migrate", json={"revision": settings["revision"]}
        )
        assert result.status_code == 200
        assert result.json()["credential_storage"]["mode"] == "keyring"
        assert "file-secret" not in result.text
