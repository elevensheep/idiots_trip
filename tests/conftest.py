import pytest

from trip_app.core.config import Settings


@pytest.fixture(autouse=True)
def isolated_app_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
