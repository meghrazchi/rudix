import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI

from app.clients.clamav_client import close_clamav, init_clamav
from app.clients.neo4j_client import close_neo4j, init_neo4j
from app.clients.object_storage_client import close_object_storage, init_object_storage
from app.clients.qdrant_client import close_async_qdrant_clients, close_qdrant, init_qdrant
from app.clients.rabbitmq_client import close_rabbitmq, init_rabbitmq
from app.clients.redis_client import (
    close_cache_redis,
    close_redis,
    init_cache_redis,
    init_redis,
)
from app.core.langfuse_tracer import init_langfuse, shutdown_langfuse
from app.core.loop_lag import start_loop_lag_monitor, stop_loop_lag_monitor
from app.core.metrics_server import warn_if_metrics_auth_disabled
from app.core.sentry import init_sentry
from app.core.tracing import init_tracing, shutdown_tracing
from app.db.session import dispose_engine
from app.domains.graph.migration_runner import run_graph_migrations

logger = logging.getLogger(__name__)


async def _tcp_reachable(host: str, port: int, timeout: float = 2.0) -> bool:
    """Return True if a TCP connection to host:port succeeds within timeout."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        await writer.wait_closed()
        return True
    except (TimeoutError, OSError):
        return False


async def probe_local_providers() -> None:
    """Log warnings when a local provider is configured but its endpoint is unreachable.

    Non-fatal: the API starts normally so that operators can diagnose connectivity
    issues without being locked out of other features.
    """
    from app.core.config import settings

    checks: list[tuple[str, str | None, str]] = [
        (
            settings.llm_default_provider,
            str(settings.local_llm_base_url) if settings.local_llm_base_url else None,
            "chat (LLM_DEFAULT_PROVIDER=local)",
        ),
        (
            settings.embedding_default_provider,
            str(settings.local_embedding_base_url) if settings.local_embedding_base_url else None,
            "embeddings (EMBEDDING_DEFAULT_PROVIDER=local)",
        ),
    ]

    for provider_key, base_url, label in checks:
        if provider_key != "local":
            continue
        if base_url is None:
            logger.warning(
                "[local-llm] %s is enabled but the base URL is not configured — "
                "set LOCAL_LLM_BASE_URL or LOCAL_EMBEDDING_BASE_URL in .env",
                label,
            )
            continue

        parsed = urlparse(base_url)
        host = parsed.hostname or "localhost"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)

        if await _tcp_reachable(host, port):
            logger.info("[local-llm] %s endpoint %s is reachable", label, base_url)
        else:
            logger.warning(
                "[local-llm] %s endpoint %s is not reachable — "
                "start the container first (e.g. make up-ollama) then restart the API",
                label,
                base_url,
            )


async def _init_optional_dependency(name: str, init: Callable[[], Awaitable[None] | None]) -> None:
    """Run a dependency init; log and continue so the API can boot degraded.

    ``/ready`` reports the dependency as down; consumers handle a ``None`` client.
    """
    try:
        outcome = init()
        if outcome is not None:
            await outcome
    except Exception as exc:
        logger.warning(
            "startup.dependency_unavailable",
            extra={"dependency": name, "error": exc.__class__.__name__},
        )


async def _reconcile_vector_index() -> None:
    """R06-08: register a building generation when the configured model changed."""
    from app.domains.vector_index.services.startup import reconcile_on_startup

    await reconcile_on_startup()


async def _check_credential_key_ring() -> None:
    """R11-02: refuse to start (staging/production) with stored keys and an empty ring."""
    from app.domains.model_provider.services.startup_check import (
        ensure_key_ring_for_stored_credentials,
    )

    await ensure_key_ring_for_stored_credentials()


def warn_removed_settings() -> None:
    """Log one warning per removed setting that is still set (R10-02).

    Reads ``os.environ`` and the dotenv files ``Settings`` reads. Only the name and the
    note are logged, never the value.
    """
    from app.core.config import ENV_FILES
    from app.core.settings.removed import REMOVED_SETTINGS, present_removed_settings

    for name in present_removed_settings(os.environ, ENV_FILES):
        logger.warning(
            "settings.removed_setting_present",
            extra={"setting": name, "note": REMOVED_SETTINGS[name]},
        )


async def drain_on_shutdown(drain_seconds: float) -> None:
    """R08-02: before clients close, let dropped chat runs finish their grace window for up
    to ``API_SHUTDOWN_DRAIN_SECONDS``, then cancel the rest. 0 keeps the old behaviour."""
    if drain_seconds <= 0:
        return
    from app.application.chat.transports.ws import drain_dropped_runs

    try:
        finished, cancelled = await drain_dropped_runs(drain_seconds)
    except Exception as exc:
        logger.warning("api.shutdown.drain_failed", extra={"error": exc.__class__.__name__})
        return
    logger.info(
        "api.shutdown.drain",
        extra={
            "finished": finished,
            "cancelled": cancelled,
            "drain_seconds": drain_seconds,
        },
    )


async def close_activity_emitter() -> None:
    """Write AI Protect events of MCP calls that are still buffered (R19-02)."""
    from app.application.ai_security.detached import detached_emitter

    await detached_emitter.close()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    from app.core.config import settings

    try:
        await _check_credential_key_ring()
        warn_removed_settings()
        warn_if_metrics_auth_disabled(settings, runtime="api")
        init_sentry(runtime="api")
        init_tracing("api")
        init_langfuse(runtime="api")
        await _init_optional_dependency("redis", init_redis)
        await _init_optional_dependency("redis_cache", init_cache_redis)
        await _init_optional_dependency("rabbitmq", init_rabbitmq)
        await _init_optional_dependency("qdrant", init_qdrant)
        await _init_optional_dependency("vector_index", _reconcile_vector_index)
        init_object_storage()
        init_clamav()
        await init_neo4j()
        if settings.should_run_graph_migrations_on_startup:
            await run_graph_migrations()
        else:
            logger.info(
                "startup.graph_migrations_skipped",
                extra={"environment": settings.environment.value},
            )
        await probe_local_providers()
        start_loop_lag_monitor()
        yield
    finally:
        await drain_on_shutdown(settings.api_shutdown_drain_seconds)
        await close_activity_emitter()
        await close_cache_redis()
        await close_redis()
        close_rabbitmq()
        close_qdrant()
        await close_async_qdrant_clients()
        close_object_storage()
        close_clamav()
        await close_neo4j()
        await stop_loop_lag_monitor()
        await dispose_engine()
        shutdown_langfuse()
        shutdown_tracing()
