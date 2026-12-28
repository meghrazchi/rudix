import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Response, status

from app.clients.neo4j_client import check_neo4j_health
from app.clients.object_storage_client import check_object_storage_health
from app.clients.qdrant_client import check_qdrant_health
from app.clients.rabbitmq_client import check_rabbitmq_health
from app.clients.redis_client import check_cache_redis_health, check_redis_health
from app.core.config import settings
from app.core.metrics import set_dependency_readiness
from app.core.sentry import capture_sentry_test_event
from app.db.session import check_database_health
from app.domains.ai.providers.factory import default_chat_model_name
from app.shared.schemas.common import HealthDependency, HealthMetadataValue, HealthResponse

router = APIRouter(tags=["health"])
READINESS_CHECK_TIMEOUT_SECONDS = 2.0


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _sanitize_url(url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.port is not None:
        host = f"{host}:{parsed.port}"
    return f"{parsed.scheme}://{host}{parsed.path or ''}"


def _build_dependency(
    *,
    ok: bool,
    detail: str | None = None,
    metadata: dict[str, HealthMetadataValue] | None = None,
) -> HealthDependency:
    return HealthDependency(
        ok=ok,
        detail=detail if not ok else None,
        metadata=metadata or {},
    )


def _openai_configuration_health() -> HealthDependency:
    key_set = settings.openai_api_key is not None
    embeddings_enabled = settings.feature_enable_embeddings
    llm_enabled = settings.feature_enable_llm
    evaluations_enabled = settings.feature_enable_evaluations
    requires_openai = embeddings_enabled or llm_enabled or evaluations_enabled

    llm_model = default_chat_model_name()
    missing_model = (embeddings_enabled and not settings.openai_embedding_model.strip()) or (
        llm_enabled and not llm_model.strip()
    )

    ok = (not requires_openai or key_set) and not missing_model
    detail = None
    if requires_openai and not key_set:
        detail = "openai_api_key_missing"
    elif missing_model:
        detail = "openai_model_missing"

    return _build_dependency(
        ok=ok,
        detail=detail,
        metadata={
            "api_key_set": key_set,
            "embedding_model": settings.openai_embedding_model if embeddings_enabled else None,
            "llm_model": llm_model if llm_enabled else None,
            "embeddings_enabled": embeddings_enabled,
            "llm_enabled": llm_enabled,
            "evaluations_enabled": evaluations_enabled,
        },
    )


async def _readiness_dependencies() -> dict[str, HealthDependency]:
    timeout = min(READINESS_CHECK_TIMEOUT_SECONDS, float(settings.request_timeout_seconds))

    async def run_async_check(check_fn: Callable[[], Awaitable[bool]]) -> bool:
        try:
            return bool(await asyncio.wait_for(check_fn(), timeout=timeout))
        except Exception:
            return False

    async def run_sync_check(check_fn: Callable[[], bool]) -> bool:
        try:
            return bool(await asyncio.wait_for(asyncio.to_thread(check_fn), timeout=timeout))
        except Exception:
            return False

    checks = [
        run_async_check(check_database_health),
        run_async_check(check_redis_health),
        run_async_check(check_rabbitmq_health),
        run_sync_check(check_qdrant_health),
        run_sync_check(check_object_storage_health),
    ]
    if settings.enterprise_graph_enabled:
        checks.append(run_async_check(check_neo4j_health))
    cache_configured = settings.redis_cache_url is not None
    if cache_configured:
        checks.append(run_async_check(check_cache_redis_health))

    results = list(await asyncio.gather(*checks))
    postgres_ok, redis_ok, rabbitmq_ok, qdrant_ok, storage_ok = results[:5]
    optional = results[5:]
    neo4j_ok: bool | None = optional.pop(0) if settings.enterprise_graph_enabled else None
    cache_ok: bool | None = optional.pop(0) if cache_configured else None

    storage_metadata: dict[str, HealthMetadataValue] = {
        "endpoint": str(settings.object_storage_endpoint),
        "bucket": settings.object_storage_bucket,
    }
    dependencies: dict[str, HealthDependency] = {
        "postgres": _build_dependency(
            ok=postgres_ok,
            detail="postgres_unreachable",
            metadata={"dsn": _sanitize_url(str(settings.database_url))},
        ),
        "redis": _build_dependency(
            ok=redis_ok,
            detail="redis_unreachable",
            metadata={"url": _sanitize_url(str(settings.redis_url))},
        ),
        "rabbitmq": _build_dependency(
            ok=rabbitmq_ok,
            detail="rabbitmq_unreachable",
            metadata={"url": _sanitize_url(str(settings.rabbitmq_url))},
        ),
        "qdrant": _build_dependency(
            ok=qdrant_ok,
            detail="qdrant_unreachable",
            metadata={
                "url": str(settings.qdrant_url),
                "collection": settings.qdrant_collection,
            },
        ),
        "object_storage": _build_dependency(
            ok=storage_ok, detail="object_storage_unreachable", metadata=storage_metadata
        ),
        # Deprecated: the name up to 1.9, the same check again for monitors that read it.
        "minio": _build_dependency(
            ok=storage_ok, detail="minio_unreachable", metadata=storage_metadata
        ),
        "openai_config": _openai_configuration_health(),
    }

    if neo4j_ok is not None:
        dependencies["neo4j"] = _build_dependency(
            ok=neo4j_ok,
            detail="neo4j_unreachable",
            metadata={
                "uri": _sanitize_url(settings.neo4j_uri or ""),
                "database": settings.neo4j_database,
            },
        )

    if cache_ok is not None:
        dependencies["redis_cache"] = _build_dependency(
            ok=cache_ok,
            detail="redis_cache_unreachable",
            metadata={"url": _sanitize_url(str(settings.redis_cache_url))},
        )

    return dependencies


def _failed_dependencies(dependencies: dict[str, HealthDependency]) -> list[str]:
    return [name for name, dependency in dependencies.items() if not dependency.ok]


def _blocking_failures(failed_dependencies: list[str]) -> list[str]:
    """Failures that make ``/ready`` answer 503: those in ``READINESS_REQUIRED_DEPENDENCIES``,
    or every failure when it is unset (R08-02)."""
    required = settings.readiness_required_dependencies
    if required is None:
        return failed_dependencies
    return [name for name in failed_dependencies if name in required]


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", timestamp=_now_utc())


@router.get("/healthz", response_model=HealthResponse, include_in_schema=False)
async def healthz() -> HealthResponse:
    return await health()


@router.get("/ready", response_model=HealthResponse)
async def ready(response: Response) -> HealthResponse:
    dependencies = await _readiness_dependencies()
    failed_dependencies = _failed_dependencies(dependencies)
    is_ready = not _blocking_failures(failed_dependencies)

    for dep_name, dep in dependencies.items():
        set_dependency_readiness(dep_name, dep.ok)

    response.status_code = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(
        # "degraded" whenever anything failed, even when only optional dependencies did.
        status="ok" if not failed_dependencies else "degraded",
        timestamp=_now_utc(),
        dependencies=dependencies,
        failed_dependencies=failed_dependencies,
    )


@router.get("/readyz", response_model=HealthResponse, include_in_schema=False)
async def readyz(response: Response) -> HealthResponse:
    return await ready(response)


@router.get("/configz")
async def configz() -> dict:
    if not settings.feature_expose_config_snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Configuration snapshot is disabled"
        )
    return settings.sanitized_snapshot()


@router.post("/sentry-test", include_in_schema=False)
async def sentry_test_event() -> dict[str, str | bool | None]:
    if not settings.is_sentry_test_event_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Sentry test endpoint is disabled"
        )

    event_id = capture_sentry_test_event(runtime="api")
    if event_id is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Sentry is not configured"
        )

    return {"status": "accepted", "event_id": event_id, "sentry_enabled": True}
