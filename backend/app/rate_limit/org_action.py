"""Per-organization limit for one sensitive action (1.1.0, R11-09).

Counts every request of the action for the organization, whoever sends it (several owners
share the budget), in a sliding window of ``RATE_LIMIT_WINDOW_SECONDS``. Follows the global
switches (``is_rate_limit_active``) and ``RATE_LIMIT_REDIS_FAILURE_MODE``.
"""

from __future__ import annotations

from fastapi import HTTPException, status

from app.clients import redis_client as redis_module
from app.core.config import RateLimitRedisFailureMode, settings
from app.core.logging import get_logger
from app.rate_limit import sliding_window

logger = get_logger("rate_limit.org_action")


def org_action_key(action: str, organization_id: str) -> str:
    return f"rate_limit:v2:{{org:{organization_id}}}:action:{action}:org"


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": "rate_limiter_unavailable", "message": "Rate limiter unavailable"},
    )


async def enforce_org_action_limit(*, action: str, organization_id: str, limit: int) -> None:
    """Raise 429 ``rate_limit_exceeded`` once the organization used ``limit`` requests."""
    if not settings.is_rate_limit_active:
        return
    closed = settings.rate_limit_redis_failure_mode == RateLimitRedisFailureMode.closed
    redis = redis_module.redis_client
    if redis is None:
        if closed:
            raise _unavailable()
        return
    try:
        result = await sliding_window.check(
            redis,
            user_key=org_action_key(action, organization_id),
            user_limit=limit,
            window_seconds=settings.rate_limit_window_seconds,
        )
    except Exception as exc:
        logger.warning(
            "rate_limit.org_action.redis_error",
            action=action,
            organization_id=organization_id,
            error=type(exc).__name__,
        )
        if closed:
            raise _unavailable() from None
        return
    if result.allowed:
        return
    retry_after = result.retry_after_seconds
    logger.info(
        "rate_limit.org_action.exceeded",
        action=action,
        organization_id=organization_id,
        retry_after_seconds=retry_after,
    )
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "rate_limit_exceeded",
            "message": f"Rate limit exceeded for {action}",
            "retry_after_seconds": retry_after,
        },
        headers={"Retry-After": str(retry_after), "X-RateLimit-Scope": "organization"},
    )
