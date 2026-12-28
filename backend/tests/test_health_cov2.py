"""Coverage round 2 for the health router (model misconfiguration, alias, config snapshot)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import health
from app.core.config import settings
from app.main import app
from app.shared.schemas.common import HealthDependency


def _patch_ready(monkeypatch: pytest.MonkeyPatch, *, qdrant: Any = True) -> None:
    async def _ok() -> bool:
        return True

    monkeypatch.setattr(health, "check_database_health", _ok)
    monkeypatch.setattr(health, "check_redis_health", _ok)
    monkeypatch.setattr(health, "check_rabbitmq_health", _ok)
    monkeypatch.setattr(
        health, "check_qdrant_health", qdrant if callable(qdrant) else lambda: qdrant
    )
    monkeypatch.setattr(health, "check_object_storage_health", lambda: True)
    monkeypatch.setattr(health, "_openai_configuration_health", lambda: HealthDependency(ok=True))


def test_openai_configuration_reports_blank_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_embeddings", True)
    monkeypatch.setattr(settings, "feature_enable_llm", False)
    monkeypatch.setattr(settings, "feature_enable_evaluations", False)
    monkeypatch.setattr(settings, "openai_embedding_model", "  ")
    dependency = health._openai_configuration_health()
    assert dependency.ok is False
    assert dependency.detail == "openai_model_missing"
    assert dependency.metadata["embeddings_enabled"] is True
    assert dependency.metadata["llm_model"] is None

    monkeypatch.setattr(settings, "openai_embedding_model", "text-embedding-3-small")
    monkeypatch.setattr(settings, "feature_enable_llm", True)
    monkeypatch.setattr(settings, "openai_llm_model", " ")
    assert health._openai_configuration_health().detail == "openai_model_missing"


def test_ready_treats_raising_synchronous_checks_as_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> bool:
        raise RuntimeError("qdrant exploded")

    _patch_ready(monkeypatch, qdrant=_boom)
    monkeypatch.setattr(settings, "readiness_required_dependencies", None)
    response = TestClient(app).get("/api/v1/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["failed_dependencies"] == ["qdrant"]
    assert body["dependencies"]["qdrant"]["detail"] == "qdrant_unreachable"
    assert "exploded" not in response.text


def test_ready_treats_raising_asynchronous_checks_as_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_ready(monkeypatch)

    async def _boom() -> bool:
        raise RuntimeError("database exploded")

    monkeypatch.setattr(health, "check_database_health", _boom)
    monkeypatch.setattr(settings, "readiness_required_dependencies", None)
    response = TestClient(app).get("/api/v1/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["failed_dependencies"] == ["postgres"]
    assert body["dependencies"]["postgres"]["detail"] == "postgres_unreachable"
    assert "exploded" not in response.text


def test_readyz_alias_matches_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_ready(monkeypatch)
    client = TestClient(app)
    ready = client.get("/api/v1/ready")
    alias = client.get("/api/v1/readyz")
    assert alias.status_code == ready.status_code == 200
    assert alias.json()["failed_dependencies"] == []
    assert alias.json()["status"] == ready.json()["status"]


def test_configz_is_hidden_when_the_snapshot_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_expose_config_snapshot", False)
    response = TestClient(app).get("/api/v1/configz")
    assert response.status_code == 404
    assert response.json()["detail"] == "Configuration snapshot is disabled"
