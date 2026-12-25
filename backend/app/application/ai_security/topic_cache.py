"""Redis cache and daily call counter of the topic check (R19-05).

Keys are ``rudix:{env}:ai_topic:{organization}:{digest}``; a value is a band letter and
whether the model confirmed it (``m1``). Neither holds text, and the organization is part of
every key.

The module clients of ``app.clients.redis_client`` are only opened by the API. A Celery worker
process therefore uses the client of ``state_redis()`` (prepared by ``worker_process_init``) and,
when ``REDIS_CACHE_URL`` is set, one of its own for the values. Without Redis every read is a
miss, and no model call is allowed: the daily limit could not be enforced.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.application.realtime.publisher import state_redis
from app.clients import redis_client as redis_module
from app.clients.factory import create_redis_client
from app.core.config import settings
from app.core.logging import get_logger
from app.models.ai_content import ConfidenceBand

_logger = get_logger("events.ai_security")
_BANDS = {"l": ConfidenceBand.low, "m": ConfidenceBand.medium, "h": ConfidenceBand.high}
_DAY_SECONDS = 86_400

_worker_values: tuple[asyncio.AbstractEventLoop, Any] | None = None

# (band, confirmed or not needed)
Cached = tuple[ConfidenceBand, bool]


def _value_client() -> Any:
    global _worker_values
    if not settings.cache_enabled:
        return None
    if settings.redis_cache_url is None:
        return state_redis()
    if redis_module.cache_redis_client is not None or redis_module.redis_client is not None:
        return redis_module.cache_redis_client  # the API process
    if state_redis() is None:
        return None
    loop = asyncio.get_running_loop()
    if _worker_values is None or _worker_values[0] is not loop:
        _worker_values = (loop, create_redis_client(settings, url=str(settings.redis_cache_url)))
    return _worker_values[1]


def _prefix(organization_id: UUID) -> str:
    return f"rudix:{settings.environment.value}:ai_topic:{organization_id}"


def _failed(operation: str, exc: Exception) -> None:
    _logger.warning(
        "ai_security.topic_cache_failed", operation=operation, error_type=type(exc).__name__
    )


async def _call(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, settings.cache_operation_timeout_ms / 1000)


async def read(organization_id: UUID, keys: Sequence[str]) -> list[Cached | None]:
    empty: list[Cached | None] = [None] * len(keys)
    if not keys:
        return empty
    try:
        client = _value_client()
        if client is None:
            return empty
        prefix = _prefix(organization_id)
        raw = await _call(client.mget([f"{prefix}:{key}" for key in keys]))
    except Exception as exc:
        _failed("read", exc)
        return empty
    return [
        (_BANDS[value[0]], value[1:] == "1") if value and value[0] in _BANDS else None
        for value in raw
    ]


async def write(organization_id: UUID, values: dict[str, Cached]) -> None:
    if not values:
        return
    try:
        client = _value_client()
        if client is None:
            return
        prefix = _prefix(organization_id)
        async with client.pipeline(transaction=False) as pipe:
            for key, (band, confirmed) in values.items():
                pipe.set(
                    f"{prefix}:{key}",
                    f"{band.value[0]}{int(confirmed)}",
                    ex=settings.ai_security_topic_cache_ttl_seconds,
                )
            await _call(pipe.execute())
    except Exception as exc:
        _failed("write", exc)


async def take_confirmation(organization_id: UUID) -> bool:
    """Reserve one of today's confirmation calls; ``False`` when none is left or unknown."""
    try:
        client = state_redis()
        if client is None:
            return False
        key = f"{_prefix(organization_id)}:calls:{datetime.now(UTC):%Y%m%d}"
        used = int(await _call(client.incr(key)))
        if used == 1:
            await _call(client.expire(key, 2 * _DAY_SECONDS))
        return used <= settings.ai_security_topic_confirm_max_per_day
    except Exception as exc:
        _failed("count", exc)
        return False
