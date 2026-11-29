# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.graph.schemas.observability import GraphAlertThresholds
from app.interfaces.http import admin_graph_observability as gobs
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]


def _snapshot(
    *,
    reachable: bool = True,
    enabled: bool = True,
    success_rate: float | None = None,
    failure_rate: float | None = None,
    fallback_rate: float | None = None,
    p95: float | None = None,
    total_entities: int = 0,
    low_confidence: int = 0,
) -> Any:
    return SimpleNamespace(
        neo4j_reachable=reachable,
        graph_enabled=enabled,
        extraction=SimpleNamespace(success_rate=success_rate),
        queries=SimpleNamespace(
            failure_rate=failure_rate, fallback_rate=fallback_rate, p95_latency_ms=p95
        ),
        entities=SimpleNamespace(
            total_entities=total_entities, low_confidence_count=low_confidence
        ),
    )


def test_no_alerts_for_a_healthy_snapshot() -> None:
    assert gobs._compute_alerts(_snapshot(), GraphAlertThresholds()) == []


def test_alerts_cover_every_threshold() -> None:
    thresholds = GraphAlertThresholds()
    unreachable = gobs._compute_alerts(_snapshot(reachable=False), thresholds)
    assert [(a.level, a.metric) for a in unreachable] == [("critical", "neo4j_reachable")]
    # a disabled graph is not an outage
    assert gobs._compute_alerts(_snapshot(reachable=False, enabled=False), thresholds) == []

    alerts = gobs._compute_alerts(
        _snapshot(
            success_rate=0.4,
            failure_rate=0.5,
            fallback_rate=0.9,
            p95=5000.0,
            total_entities=10,
            low_confidence=5,
        ),
        thresholds,
    )
    by_metric = {a.metric: a for a in alerts}
    assert set(by_metric) == {
        "extraction_failure_rate",
        "graphrag_failure_rate",
        "graphrag_fallback_rate",
        "graphrag_latency_ms_p95",
        "low_confidence_entity_rate",
    }
    assert by_metric["extraction_failure_rate"].level == "critical"
    assert "5000 ms" in by_metric["graphrag_latency_ms_p95"].message
    assert "50% of entities" in by_metric["low_confidence_entity_rate"].message

    mild = gobs._compute_alerts(_snapshot(success_rate=0.7), thresholds)
    assert [(a.metric, a.level) for a in mild] == [("extraction_failure_rate", "warning")]


@pytest.mark.asyncio
async def test_endpoint_reports_neo4j_reachability_when_driver_is_available(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(gobs, "get_driver", lambda: object())

    async def healthy() -> bool:
        return True

    monkeypatch.setattr(gobs, "check_neo4j_health", healthy)

    resp = await cov_client.get("/api/v1/admin/graph/observability", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["neo4j_reachable"] is True
