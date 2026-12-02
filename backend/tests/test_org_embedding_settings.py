"""Organization embedding settings validation (1.1.0, R11-08)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.test_settings_split import SNAPSHOT_ENV


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for key, value in {**SNAPSHOT_ENV, **env}.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_retire_grace_at_least_the_registry_cache_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = _settings(
        monkeypatch,
        ORG_EMBEDDING_RETIRE_GRACE_SECONDS="60",
        VECTOR_INDEX_REGISTRY_CACHE_SECONDS="60",
    )
    assert loaded.org_embedding_retire_grace_seconds == 60


def test_retire_grace_below_the_registry_cache_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A process caches the organization's index state for VECTOR_INDEX_REGISTRY_CACHE_SECONDS;
    # purging the previous generation sooner would leave its queries without results.
    with pytest.raises(ValidationError, match="ORG_EMBEDDING_RETIRE_GRACE_SECONDS"):
        _settings(
            monkeypatch,
            ORG_EMBEDDING_RETIRE_GRACE_SECONDS="10",
            VECTOR_INDEX_REGISTRY_CACHE_SECONDS="30",
        )
