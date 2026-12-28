"""Status page probes (R10-05): storage, mapping, GET /status merge, beat task."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")

from app.clients import object_storage_client as storage_client_module
from app.clients import redis_client as redis_module
from app.core import metrics
from app.core.config import Settings, settings
from app.db.session import get_db_session
from app.domains.admin.services import status_probes as probes
from app.main import app
from app.models.incident import Incident
from app.models.organization import Organization
from app.shared.schemas.common import HealthDependency
from app.workers import celery_app as celery_module
from app.workers import status_probe_tasks
from tests.redis_fakes import FakeClock, FakeRedis

NOW = 1_000_000.0
_REAL_GET_STORAGE_CLIENT = storage_client_module.get_object_storage_client


@pytest.fixture(autouse=True)
def _no_object_storage_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    """The task connects the storage lazily; tests never reach a real endpoint."""
    monkeypatch.setattr(storage_client_module, "get_object_storage_client", lambda **_: None)


def _ready(**ok: bool) -> dict[str, HealthDependency]:
    names = {
        "postgres": True,
        "object_storage": True,
        "rabbitmq": True,
        "qdrant": True,
        "redis": True,
    }
    names.update(ok)
    return {name: HealthDependency(ok=value) for name, value in names.items()}


def _check(value: dict[str, HealthDependency]) -> Any:
    async def check() -> dict[str, HealthDependency]:
        return value

    return check


async def _stored(redis: FakeRedis, **ok: bool) -> None:
    result = await probes.run_probe(_check(_ready(**ok)))
    await probes.store_result(redis, result)


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis(clock=FakeClock(1_000))
    monkeypatch.setattr(redis_module, "redis_client", fake)
    monkeypatch.setattr(settings, "status_page_probes_enabled", True)
    monkeypatch.setattr(settings, "status_page_probe_stale_seconds", 300)
    monkeypatch.setattr(probes, "clock", lambda: NOW)
    return fake


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncClient:
    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c
    app.dependency_overrides.clear()


async def _status(client: AsyncClient) -> dict[str, Any]:
    response = await client.get(f"{settings.api_prefix}/status")
    assert response.status_code == 200
    return response.json()


def _states(data: dict[str, Any]) -> dict[str, str]:
    return {c["key"]: c["status"] for c in data["components"]}


@pytest.mark.asyncio
async def test_disabled_output_is_unchanged(
    client: AsyncClient, redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _stored(redis, postgres=False)
    monkeypatch.setattr(settings, "status_page_probes_enabled", False)
    data = await _status(client)
    assert data["overall_status"] == "operational"
    assert set(_states(data).values()) == {"operational"}
    assert redis.commands == ["SET"]  # the endpoint did not even read the result


@pytest.mark.asyncio
async def test_fresh_failure_degrades_mapped_components(
    client: AsyncClient, redis: FakeRedis
) -> None:
    await _stored(redis, qdrant=False)
    data = await _status(client)
    assert _states(data) == {
        "web_app": "operational",
        "api": "operational",
        "documents": "degraded",
        "answering": "degraded",
        "integrations": "operational",
    }
    assert data["overall_status"] == "degraded"
    assert "qdrant" not in json.dumps(data)


@pytest.mark.asyncio
async def test_database_down_is_an_outage_for_the_api_only(
    client: AsyncClient, redis: FakeRedis
) -> None:
    await _stored(redis, postgres=False)
    states = _states(await _status(client))
    assert states["api"] == "outage"
    assert states["documents"] == states["answering"] == "degraded"


@pytest.mark.asyncio
async def test_all_documents_dependencies_down_is_an_outage(
    client: AsyncClient, redis: FakeRedis
) -> None:
    await _stored(redis, postgres=False, object_storage=False, rabbitmq=False, qdrant=False)
    assert _states(await _status(client))["documents"] == "outage"


@pytest.mark.asyncio
async def test_healthy_result_changes_nothing(client: AsyncClient, redis: FakeRedis) -> None:
    await _stored(redis)
    assert (await _status(client))["overall_status"] == "operational"


@pytest.mark.asyncio
async def test_stale_or_missing_or_broken_result_is_ignored(
    client: AsyncClient, redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _status(client))["overall_status"] == "operational"  # missing
    await _stored(redis, postgres=False)
    monkeypatch.setattr(probes, "clock", lambda: NOW + 301)
    assert (await _status(client))["overall_status"] == "operational"  # stale
    monkeypatch.setattr(probes, "clock", lambda: NOW - 5)
    assert (await _status(client))["overall_status"] == "operational"  # from the future
    await redis.set(probes.probe_key(), "not json")
    monkeypatch.setattr(probes, "clock", lambda: NOW)
    assert (await _status(client))["overall_status"] == "operational"


@pytest.mark.asyncio
async def test_redis_read_failure_is_ignored(
    client: AsyncClient, redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(key: str) -> str:
        raise RuntimeError("redis down")

    monkeypatch.setattr(redis, "get", boom)
    assert (await _status(client))["overall_status"] == "operational"
    monkeypatch.setattr(redis_module, "redis_client", None)
    assert (await _status(client))["overall_status"] == "operational"


@pytest.mark.asyncio
async def test_maintenance_keeps_precedence_and_worse_incident_wins(
    client: AsyncClient,
    db_session: AsyncSession,
    redis: FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = Organization(name="Probe Org", slug=f"probe-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.commit()
    now = datetime.now(tz=UTC)

    def incident(title: str, severity: str, services: list[str]) -> Incident:
        return Incident(
            id=uuid4(),
            organization_id=org.id,
            title=title,
            status="investigating",
            severity=severity,
            affected_services=services,
            message=title,
            is_public=True,
            started_at=now,
            created_at=now,
            updated_at=now,
        )

    db_session.add_all(
        [
            incident("Scheduled maintenance", "low", ["api"]),
            incident("Document processing outage", "critical", ["document"]),
        ]
    )
    await db_session.commit()
    monkeypatch.setattr(settings, "public_status_organization_slug", org.slug)
    await _stored(redis, postgres=False)
    states = _states(await _status(client))
    assert states["api"] == "maintenance"
    assert states["documents"] == "outage"
    assert states["answering"] == "degraded"


def test_worse_state_and_component_state_edges() -> None:
    assert probes.worse_state("maintenance", "outage") == "maintenance"
    assert probes.worse_state("degraded", "operational") == "degraded"
    assert probes.worse_state("operational", None) == "operational"
    assert probes.worse_state("unknown", "degraded") == "degraded"
    only_queue = probes.ProbeResult(NOW, {"queue": False})
    assert probes.probe_component_state("api", only_queue) is None
    assert probes.probe_component_state("web_app", only_queue) is None
    assert probes.probe_component_state("api", None) is None
    parsed = probes.parse(b'{"checked_at": 1, "dependencies": {"queue": true, "x": true}}')
    assert parsed == probes.ProbeResult(1.0, {"queue": True})


@pytest.mark.asyncio
async def test_run_probe_maps_dependencies_and_sets_gauges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    result = await probes.run_probe(_check(_ready(object_storage=False)))
    assert result.dependencies == {
        "database": True,
        "object_storage": False,
        "queue": True,
        "vector_store": True,
    }
    assert metrics.STATUS_PROBE_UP.labels(dependency="object_storage")._value.get() == 0.0
    assert metrics.STATUS_PROBE_UP.labels(dependency="database")._value.get() == 1.0


def test_gauge_failure_and_disabled_metrics_are_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics.set_status_probe_up("database", True)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(metrics, "STATUS_PROBE_UP", None)
    metrics.set_status_probe_up("database", True)


@pytest.mark.asyncio
async def test_task_is_a_noop_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "status_page_probes_enabled", False)

    async def never() -> dict[str, HealthDependency]:
        raise AssertionError("must not run")

    monkeypatch.setattr(status_probe_tasks, "_readiness_dependencies", never)
    assert await status_probe_tasks.probe_once() == {"enabled": False, "dependencies": {}}


@pytest.mark.asyncio
async def test_task_stores_a_result_with_the_stale_ttl(
    redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status_probe_tasks, "_readiness_dependencies", _check(_ready(qdrant=False)))
    out = await status_probe_tasks.probe_once()
    assert out["dependencies"]["vector_store"] is False
    stored = json.loads(await redis.get(probes.probe_key()) or "{}")
    assert stored["dependencies"]["database"] is True
    assert redis.keyspace.expires_at_ms[probes.probe_key()] - redis.clock.now_ms == 300_000
    assert probes.probe_key() == f"rudix:{settings.environment.value}:status:probe:v1"


@pytest.mark.asyncio
async def test_task_owns_its_client_and_survives_store_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "status_page_probes_enabled", True)
    monkeypatch.setattr(redis_module, "redis_client", None)
    monkeypatch.setattr(status_probe_tasks, "_readiness_dependencies", _check(_ready()))
    closed: list[bool] = []

    class Broken:
        async def set(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("redis down")

        async def aclose(self) -> None:
            closed.append(True)

    monkeypatch.setattr(status_probe_tasks, "create_redis_client", lambda _s: Broken())
    out = await status_probe_tasks.probe_once()
    assert out["enabled"] is True
    assert closed == [True]


def test_task_wrapper_runs_probe_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "status_page_probes_enabled", False)
    out = status_probe_tasks.status_page_probe_task.run()
    assert out == {"enabled": False, "dependencies": {}}


def test_task_is_included_routed_and_scheduled() -> None:
    assert "app.workers.status_probe_tasks" in celery_module.INCLUDE
    route = celery_module.TASK_ROUTES["ops.status_page.probe"]
    assert route["queue"] == settings.celery_task_default_queue
    entry = celery_module.BEAT_SCHEDULE["ops-status-page-probe"]
    assert entry["task"] == status_probe_tasks.STATUS_PAGE_PROBE_TASK
    assert entry["schedule"] == settings.status_page_probe_interval_seconds == 60
    assert entry["options"] == {"expires": 60}
    assert "ops.status_page.probe" in celery_module.celery_app.tasks


@pytest.mark.parametrize("bad", [14, 601])
def test_interval_bounds(bad: int) -> None:
    assert settings.status_page_probes_enabled is False
    with pytest.raises(ValidationError):
        Settings(_env_file=None, status_page_probe_interval_seconds=bad)  # type: ignore[call-arg]


def _patch_network_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real ``_readiness_dependencies``; only the network calls of the other checks are faked."""
    from app.api import health

    async def up() -> bool:
        return True

    for name in ("check_database_health", "check_rabbitmq_health"):
        monkeypatch.setattr(health, name, up)
    monkeypatch.setattr(health, "check_qdrant_health", lambda: True)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "redis_cache_url", None)


@pytest.mark.asyncio
async def test_task_initialises_object_storage_in_a_fresh_worker_process(
    redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker child that never touched the storage has no client; the probe must not report
    object storage down (and degrade ``documents``) only because of that."""
    _patch_network_checks(monkeypatch)
    monkeypatch.setattr(
        storage_client_module, "get_object_storage_client", _REAL_GET_STORAGE_CLIENT
    )
    monkeypatch.setattr(storage_client_module, "object_storage_client", None)
    monkeypatch.setattr(settings, "object_storage_bootstrap_bucket", False)

    class Bucket:
        def head_bucket(self, **_: Any) -> None:
            return None

    monkeypatch.setattr(storage_client_module, "create_object_storage_client", lambda _s: Bucket())
    out = await status_probe_tasks.probe_once()
    assert out["dependencies"]["object_storage"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("cache_url", [None, "redis://cache.invalid:6379/0"])
@pytest.mark.parametrize("close_fails", [False, True])
async def test_task_leaves_the_worker_redis_globals_as_it_found_them(
    monkeypatch: pytest.MonkeyPatch, cache_url: str | None, close_fails: bool
) -> None:
    """The readiness Redis check connects the module-level clients when they are unset; in a
    worker that would switch other code (cache invalidation, realtime) to them, so the task
    closes what it opened and restores ``None``."""
    _patch_network_checks(monkeypatch)
    monkeypatch.setattr(settings, "redis_cache_url", cache_url)
    monkeypatch.setattr(settings, "status_page_probes_enabled", True)
    monkeypatch.setattr(redis_module, "redis_client", None)
    monkeypatch.setattr(redis_module, "cache_redis_client", None)
    opened: list[FakeRedis] = []
    closed: list[FakeRedis] = []

    def make(_s: Any, **_: Any) -> FakeRedis:
        client = FakeRedis(clock=FakeClock(1_000))

        async def aclose() -> None:
            closed.append(client)
            if close_fails and len(closed) > 1:
                raise RuntimeError("close failed")

        async def ping() -> bool:
            return True

        client.aclose = aclose  # type: ignore[method-assign]
        client.ping = ping  # type: ignore[attr-defined]
        opened.append(client)
        return client

    monkeypatch.setattr(redis_module, "create_redis_client", make)
    monkeypatch.setattr(status_probe_tasks, "create_redis_client", make)
    out = await status_probe_tasks.probe_once()
    assert out["enabled"] is True
    assert redis_module.redis_client is None
    assert redis_module.cache_redis_client is None
    # readiness state client (+ cache client) + the client that stored the result
    assert len(opened) == (3 if cache_url else 2)
    assert sorted(map(id, closed)) == sorted(map(id, opened))


@pytest.mark.asyncio
async def test_task_calls_no_llm_email_or_payment_provider(
    redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real readiness checks (network calls of the stores faked): no HTTP client request
    (OpenAI, Resend, Postmark, Stripe all go through httpx) and no SMTP connection."""
    import smtplib

    import httpx

    _patch_network_checks(monkeypatch)
    calls: list[str] = []

    def record(name: str) -> Any:
        def blocked(*_: Any, **__: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"{name} must not be called")

        return blocked

    monkeypatch.setattr(httpx.Client, "send", record("httpx.Client.send"))
    monkeypatch.setattr(httpx.AsyncClient, "send", record("httpx.AsyncClient.send"))
    monkeypatch.setattr(smtplib, "SMTP", record("smtplib.SMTP"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", record("smtplib.SMTP_SSL"))
    monkeypatch.setattr(settings, "openai_api_key", None)
    out = await status_probe_tasks.probe_once()
    assert out["enabled"] is True
    assert set(out["dependencies"]) == set(probes.PROBE_DEPENDENCIES)
    assert calls == []
