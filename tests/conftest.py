import pytest


@pytest.fixture(autouse=True)
def no_automatic_model(monkeypatch):
    """Keep CLI tests off the developer's own Ollama; they fall back to the bundled name."""

    async def choose(config, **_):
        return None

    monkeypatch.setattr("smok.gui.model_catalog.choose_installed_model", choose)
