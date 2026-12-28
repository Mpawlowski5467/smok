import pytest


@pytest.fixture(autouse=True)
def own_projects_data(monkeypatch, tmp_path_factory):
    """Keep the developer's recent projects and choices out of tests, and tests out of them."""
    monkeypatch.setenv("SMOK_PROJECTS_DATA", str(tmp_path_factory.mktemp("projects-data")))


@pytest.fixture(autouse=True)
def no_automatic_model(monkeypatch):
    """Keep CLI tests off the developer's own Ollama; they fall back to the bundled name."""

    async def choose(config, **_):
        return None

    monkeypatch.setattr("smok.gui.model_catalog.choose_installed_model", choose)
