from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import boto3  # type: ignore[import-untyped]
import httpx
from botocore.config import Config  # type: ignore[import-untyped]
from qdrant_client import AsyncQdrantClient, QdrantClient
from qdrant_client.http.models import Distance
from redis.asyncio import Redis

from app.clients.docproc_client import DocprocClient, DocprocError, get_docproc_breaker
from app.core.config import QdrantDistance, Settings


def create_redis_client(config: Settings, *, url: str | None = None) -> Redis:
    """Redis client for ``REDIS_URL``, or for ``url`` (R08-05 ``REDIS_CACHE_URL``)."""
    return Redis.from_url(
        url or str(config.redis_url),
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=config.redis_socket_connect_timeout_seconds,
        socket_timeout=config.redis_socket_timeout_seconds,
        retry_on_timeout=True,
    )


def get_rabbitmq_host_port(config: Settings) -> tuple[str, int]:
    parsed = urlsplit(str(config.rabbitmq_url))
    host = parsed.hostname
    if host is None:
        raise ValueError("rabbitmq_url is missing host")
    port = parsed.port
    if port is None:
        port = 5671 if parsed.scheme == "amqps" else 5672
    return host, port


def create_object_storage_client(config: Settings) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=str(config.object_storage_endpoint),
        aws_access_key_id=config.object_storage_access_key,
        aws_secret_access_key=config.object_storage_secret_key.get_secret_value(),
        config=Config(
            connect_timeout=config.dependency_connect_timeout_seconds,
            read_timeout=config.dependency_read_timeout_seconds,
            retries={
                "mode": "standard",
                "total_max_attempts": config.dependency_max_retries + 1,
            },
            s3={"addressing_style": "path"},
        ),
    )


def create_storage_copy_client(
    config: Settings, *, endpoint: str, access_key: str, secret_key: str, max_connections: int
) -> Any:
    """S3 client of one side of ``scripts/storage_copy.py``: long reads, and retries, which
    the request-path client leaves out."""
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(
            connect_timeout=max(5.0, config.dependency_connect_timeout_seconds),
            read_timeout=max(60.0, config.dependency_read_timeout_seconds),
            retries={"mode": "standard", "total_max_attempts": 5},
            max_pool_connections=max_connections,
            s3={"addressing_style": "path"},
        ),
    )


def create_qdrant_client(config: Settings, *, timeout_seconds: float | None = None) -> QdrantClient:
    """Sync Qdrant client. ``timeout_seconds`` overrides ``QDRANT_TIMEOUT_SECONDS`` for
    long operations (backup snapshots, R08-06); request paths keep the configured value."""
    seconds = config.qdrant_timeout_seconds if timeout_seconds is None else timeout_seconds
    return QdrantClient(
        url=str(config.qdrant_url),
        api_key=config.qdrant_api_key.get_secret_value() if config.qdrant_api_key else None,
        timeout=max(1, round(seconds)),
    )


def create_async_qdrant_client(config: Settings, *, timeout_seconds: float) -> AsyncQdrantClient:
    """``AsyncQdrantClient`` for one event loop (R06-07); the timeout is whole seconds."""
    return AsyncQdrantClient(
        url=str(config.qdrant_url),
        api_key=config.qdrant_api_key.get_secret_value() if config.qdrant_api_key else None,
        timeout=max(1, round(timeout_seconds)),
    )


def qdrant_distance_to_model(distance: QdrantDistance) -> Distance:
    mapping = {
        QdrantDistance.cosine: Distance.COSINE,
        QdrantDistance.dot: Distance.DOT,
        QdrantDistance.euclid: Distance.EUCLID,
        QdrantDistance.manhattan: Distance.MANHATTAN,
    }
    return mapping[distance]


def create_docproc_client(config: Settings) -> DocprocClient:
    """docproc client for one event loop (R15-03); close it with ``aclose`` or ``async with``.

    Raises ``DocprocError("not_configured")`` when ``DOCPROC_URL`` or
    ``DOCPROC_SHARED_SECRET`` is unset. The circuit breaker is shared per process.
    """
    if config.docproc_url is None or config.docproc_shared_secret is None:
        raise DocprocError("not_configured")
    http = httpx.AsyncClient(
        base_url=str(config.docproc_url).rstrip("/"),
        timeout=httpx.Timeout(
            config.docproc_request_timeout_seconds,
            connect=config.docproc_connect_timeout_seconds,
        ),
        follow_redirects=False,
    )
    return DocprocClient(
        http=http,
        secret=config.docproc_shared_secret.get_secret_value().encode("utf-8"),
        token_ttl_seconds=config.docproc_token_ttl_seconds,
        max_retries=config.docproc_max_retries,
        backoff_seconds=config.docproc_retry_backoff_seconds,
        backoff_max_seconds=config.docproc_retry_backoff_max_seconds,
        breaker=get_docproc_breaker(
            threshold=config.docproc_breaker_failure_threshold,
            reset_seconds=config.docproc_breaker_reset_seconds,
        ),
        call_budget_seconds=config.docproc_call_budget_seconds,
    )
