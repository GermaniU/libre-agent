"""Shared test isolation: never read the developer's real profiles (~/.localagent)."""
import pytest

import profiles


@pytest.fixture(autouse=True)
def _isolated_profiles_home(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALAGENT_DEFAULT_PROFILE", raising=False)
    monkeypatch.setenv("LOCALAGENT_HOME", str(tmp_path / "la-home"))
    profiles._default_cache.update(name=None, at=0.0, profile=None)
    yield
    profiles._default_cache.update(name=None, at=0.0, profile=None)
