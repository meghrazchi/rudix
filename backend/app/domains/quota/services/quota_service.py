"""Business logic for quota and rate-limit policy management.

Handles policy upsert/delete with change-log snapshotting, usage tracking,
quota enforcement checks, and override resolution.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings
from app.domains.quota.repositories.quota_repository import KEEP_STAGE_LIMITS, QuotaRepository
from app.domains.quota.schemas.quota_schemas import (
    OrgQuotaDashboardResponse,
    QuotaCheckResult,
    QuotaType,
    QuotaUsageItem,
    ResetWindow,
)
from app.models.organization_member import OrganizationMember
from app.models.quotas import OrgQuotaPolicy, OrgQuotaUsage

_repo = QuotaRepository()

NEAR_LIMIT_THRESHOLD = 0.80

# System defaults — no limits out of the box; orgs configure their own
SYSTEM_DEFAULT_LIMITS: dict[str, dict] = {
    QuotaType.seats: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.none,
    },
    QuotaType.uploads: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_day,
    },
    QuotaType.questions: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_day,
    },
    QuotaType.tokens: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_month,
    },
    QuotaType.storage_bytes: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.none,
    },
    QuotaType.evaluations: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_day,
    },
    QuotaType.api_calls: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_minute,
    },
    QuotaType.connectors: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.none,
    },
    QuotaType.agent_runs: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_day,
    },
    QuotaType.automation_runs: {
        "soft_limit": None,
        "hard_limit": None,
        "reset_window": ResetWindow.per_day,
    },
}


def _compute_next_reset(window: str, now: datetime) -> datetime | None:
    """Return when the current usage window ends, or None for permanent caps."""
    if window == ResetWindow.none:
        return None
    if window == ResetWindow.per_minute:
        return now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if window == ResetWindow.per_hour:
        return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if window == ResetWindow.per_day:
        return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if window == ResetWindow.per_month:
        if now.month == 12:
            return now.replace(
                year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0
            )
        return now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


# Set on a session whose transaction must stay read-only (the chat pipeline's read phase,
# R05-02): ``check_quota`` then counts an expired window as zero instead of resetting it, and
# the increment of the final write resets it.
DEFER_WINDOW_RESET_INFO_KEY = "quota_defer_window_reset"


def defers_window_reset(db_session: object) -> bool:
    info = getattr(db_session, "info", None)
    return isinstance(info, dict) and bool(info.get(DEFER_WINDOW_RESET_INFO_KEY, False))


def _reset_window_expired(next_reset_at: datetime | None, now: datetime) -> bool:
    normalized_next_reset_at = _normalize_utc(next_reset_at)
    return normalized_next_reset_at is not None and normalized_next_reset_at <= now


def _policy_snapshot(policy: OrgQuotaPolicy) -> dict:
    snapshot: dict[str, Any] = {"limits": dict(policy.limits or {})}
    if policy.stage_limits is not None:
        snapshot["stage_limits"] = dict(policy.stage_limits)
    return snapshot


async def _current_seat_count(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
) -> int:
    result = await db_session.execute(
        select(func.count(OrganizationMember.id)).where(
            OrganizationMember.organization_id == organization_id
        )
    )
    return int(result.scalar_one())


def get_effective_limits(policy: OrgQuotaPolicy | None) -> dict[str, dict]:
    """Merge org policy over system defaults for all quota types."""
    return _merge_limits(dict(policy.limits or {}) if policy is not None else None)


NAMESPACE_QUOTA_POLICY = "quota_policy"
_LIMITS_ADAPTER: TypeAdapter[dict[str, dict[str, Any]] | None] = TypeAdapter(
    dict[str, dict[str, Any]] | None
)


async def get_effective_limits_cached(
    db_session: AsyncSession, *, organization_id: UUID
) -> dict[str, dict]:
    """Effective limits with the organisation's policy limits cached (R05-05).

    Only the policy's ``limits`` are cached (namespace ``quota_policy``, TTL
    ``CACHE_TTL_POLICIES_SECONDS``), never usage counters; the system defaults are merged on
    every call. Policy writes bump the organisation's cache version on commit.
    """

    async def load() -> dict[str, dict[str, Any]] | None:
        policy = await _repo.get_policy(db_session, organization_id=organization_id)
        return dict(policy.limits or {}) if policy is not None else None

    limits = await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_QUOTA_POLICY,
        key_id="limits",
        ttl=settings.cache_ttl_policies_seconds,
        adapter=_LIMITS_ADAPTER,
        loader=load,
    )
    return _merge_limits(limits)


_STAGE_LIMITS_ADAPTER: TypeAdapter[dict[str, bool] | None] = TypeAdapter(dict[str, bool] | None)


async def get_stage_limits_cached(
    db_session: AsyncSession, *, organization_id: UUID
) -> dict[str, bool] | None:
    """The policy's ``stage_limits`` (0.9.0, R09-09), cached next to the limits.

    Same scope, namespace, and TTL as ``get_effective_limits_cached`` (key ``stage_limits``),
    so a policy write invalidates both on commit. ``None`` when there is no policy or the
    policy sets none: every optional stage is allowed.
    """

    async def load() -> dict[str, bool] | None:
        policy = await _repo.get_policy(db_session, organization_id=organization_id)
        if policy is None or policy.stage_limits is None:
            return None
        return {str(k): v for k, v in dict(policy.stage_limits).items() if isinstance(v, bool)}

    return await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_QUOTA_POLICY,
        key_id="stage_limits",
        ttl=settings.cache_ttl_policies_seconds,
        adapter=_STAGE_LIMITS_ADAPTER,
        loader=load,
    )


def _merge_limits(limits: dict[str, Any] | None) -> dict[str, dict]:
    effective: dict[str, dict] = {}
    for qt in QuotaType:
        default = dict(SYSTEM_DEFAULT_LIMITS[qt])
        if limits is not None:
            org_config = limits.get(qt)
            if org_config is not None:
                effective[qt] = {**default, **org_config}
                continue
        effective[qt] = default
    return effective


def _usage_item(
    quota_type: str,
    usage: OrgQuotaUsage | None,
    limit_config: dict,
) -> QuotaUsageItem:
    current = usage.current_value if usage is not None else 0
    soft = limit_config.get("soft_limit")
    hard = limit_config.get("hard_limit")
    reset_window = limit_config.get("reset_window", ResetWindow.per_day)
    next_reset_at = _normalize_utc(usage.next_reset_at) if usage is not None else None

    near = False
    over_soft = False
    over_hard = False

    ref_limit = hard if hard is not None else soft
    if ref_limit is not None and ref_limit > 0:
        near = current >= (ref_limit * NEAR_LIMIT_THRESHOLD)
    if soft is not None:
        over_soft = current > soft
    if hard is not None:
        over_hard = current > hard

    return QuotaUsageItem(
        quota_type=quota_type,
        current_value=current,
        soft_limit=soft,
        hard_limit=hard,
        reset_window=reset_window,
        next_reset_at=next_reset_at,
        near_limit=near,
        over_soft_limit=over_soft,
        over_hard_limit=over_hard,
    )


async def upsert_policy_with_log(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    limits: dict,
    updated_by_id: UUID | None,
    change_note: str | None,
    stage_limits: dict | object | None = KEEP_STAGE_LIMITS,
) -> OrgQuotaPolicy:
    """Upsert org quota policy and append a change-log entry.

    ``stage_limits`` (0.9.0) is written only when passed; billing plan changes pass it.
    """
    policy = await _repo.upsert_policy(
        db_session,
        organization_id=organization_id,
        limits=limits,
        updated_by_id=updated_by_id,
        bump_version=True,
        stage_limits=stage_limits,
    )
    await _repo.create_change_log_entry(
        db_session,
        organization_id=organization_id,
        policy_id=policy.id,
        version_number=policy.version,
        policy_snapshot=_policy_snapshot(policy),
        change_note=change_note,
        changed_by_id=updated_by_id,
    )
    return policy


async def delete_policy_with_log(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    deleted_by_id: UUID | None,
    change_note: str | None,
) -> None:
    """Remove org quota policy (resets org to system defaults)."""
    policy = await _repo.get_policy(db_session, organization_id=organization_id)
    if policy is None:
        return
    await _repo.create_change_log_entry(
        db_session,
        organization_id=organization_id,
        policy_id=policy.id,
        version_number=policy.version + 1,
        policy_snapshot={**_policy_snapshot(policy), "_action": "reset"},
        change_note=change_note or "Reset to system defaults",
        changed_by_id=deleted_by_id,
    )
    await _repo.delete_policy(db_session, policy)


async def get_quota_dashboard(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
) -> OrgQuotaDashboardResponse:
    """Build a dashboard of all quota types with current usage vs limits."""
    now = datetime.now(UTC)
    policy = await _repo.get_policy(db_session, organization_id=organization_id)
    effective = get_effective_limits(policy)
    all_usage = await _repo.list_usage(db_session, organization_id=organization_id)
    usage_map = {u.quota_type: u for u in all_usage}

    items: list[QuotaUsageItem] = []
    has_overages = False

    for qt in QuotaType:
        limit_config = effective.get(qt, SYSTEM_DEFAULT_LIMITS[qt])
        usage = usage_map.get(qt)

        if qt == QuotaType.seats:
            current = await _current_seat_count(db_session, organization_id=organization_id)
            item = _usage_item(
                qt,
                OrgQuotaUsage(
                    organization_id=organization_id,
                    quota_type=qt,
                    current_value=current,
                    period_start=now,
                    next_reset_at=None,
                ),
                limit_config,
            )
            items.append(item)
            if item.over_hard_limit or item.over_soft_limit:
                has_overages = True
            continue

        # Reset expired counters before building the dashboard view
        if _reset_window_expired(usage.next_reset_at if usage is not None else None, now):
            window = limit_config.get("reset_window", ResetWindow.per_day)
            next_reset = _compute_next_reset(window, now)
            await _repo.reset_usage(db_session, usage, next_reset_at=next_reset, now=now)

        item = _usage_item(qt, usage, limit_config)
        items.append(item)
        if item.over_hard_limit or item.over_soft_limit:
            has_overages = True

    return OrgQuotaDashboardResponse(
        organization_id=str(organization_id),
        policy_version=policy.version if policy is not None else 0,
        quota_usage=items,
        has_overages=has_overages,
        checked_at=now,
    )


async def check_quota(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    quota_type: QuotaType,
    requested_amount: int = 1,
    current_value_override: int | None = None,
    reset_expired: bool | None = None,
) -> QuotaCheckResult:
    """Check whether the requested action would exceed quota limits.

    ``reset_expired=False`` keeps the check read-only: an expired window counts as zero and
    is left for ``increment_quota_usage`` to reset. ``None`` (the default) resets unless the
    session is marked with ``DEFER_WINDOW_RESET_INFO_KEY`` (the chat pipeline's read phase,
    R05-02).
    """
    if reset_expired is None:
        reset_expired = not defers_window_reset(db_session)
    now = datetime.now(UTC)
    effective = await get_effective_limits_cached(db_session, organization_id=organization_id)
    limit_config = effective.get(quota_type, SYSTEM_DEFAULT_LIMITS[quota_type])

    window = limit_config.get("reset_window", ResetWindow.per_day)
    next_reset_at: datetime | None = None

    if quota_type == QuotaType.seats:
        current = (
            current_value_override
            if current_value_override is not None
            else await _current_seat_count(db_session, organization_id=organization_id)
        )
    else:
        usage = await _repo.get_usage(
            db_session, organization_id=organization_id, quota_type=quota_type
        )

        # Reset if window has expired
        if (
            not reset_expired
            and usage is not None
            and _reset_window_expired(usage.next_reset_at, now)
        ):
            current = 0
            next_reset_at = _compute_next_reset(window, now)
        elif _reset_window_expired(usage.next_reset_at if usage is not None else None, now):
            next_reset = _compute_next_reset(window, now)
            await _repo.reset_usage(db_session, usage, next_reset_at=next_reset, now=now)
            # The row is refreshed: another request may have reset and incremented first.
            current = usage.current_value
            next_reset_at = _normalize_utc(usage.next_reset_at)
        else:
            current = usage.current_value if usage is not None else 0
            next_reset_at = (
                _normalize_utc(usage.next_reset_at)
                if usage is not None
                else _compute_next_reset(window, now)
            )

    projected = current + requested_amount
    soft = limit_config.get("soft_limit")
    hard = limit_config.get("hard_limit")

    over_hard = hard is not None and projected > hard
    over_soft = soft is not None and projected > soft

    ref_limit = hard if hard is not None else soft
    near = False
    if ref_limit is not None and ref_limit > 0:
        near = projected >= (ref_limit * NEAR_LIMIT_THRESHOLD)

    return QuotaCheckResult(
        quota_type=quota_type,
        allowed=not over_hard,
        near_limit=near,
        over_soft_limit=over_soft,
        over_hard_limit=over_hard,
        current_value=current,
        effective_hard_limit=hard,
        effective_soft_limit=soft,
        reset_window=window,
        next_reset_at=next_reset_at,
    )


async def increment_quota_usage(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    quota_type: QuotaType,
    amount: int = 1,
) -> int | None:
    """Atomically increment the usage counter and return the new value.

    Returns None for seats, which are counted from memberships. The increment is an
    atomic database upsert and an expired window is reset at most once.

    Known limit: ``check_quota`` and this call are separate steps in the request
    pipeline, so a burst of concurrent requests can overshoot a hard limit by the
    number of requests in flight. Closing that gap is planned for 0.5.0.
    """
    if quota_type == QuotaType.seats:
        return None
    now = datetime.now(UTC)
    effective = await get_effective_limits_cached(db_session, organization_id=organization_id)
    limit_config = effective.get(quota_type, SYSTEM_DEFAULT_LIMITS[quota_type])
    window = limit_config.get("reset_window", ResetWindow.per_day)

    usage = await _repo.get_usage(
        db_session, organization_id=organization_id, quota_type=quota_type
    )

    if _reset_window_expired(usage.next_reset_at if usage is not None else None, now):
        # Window has expired — reset before incrementing
        next_reset = _compute_next_reset(window, now)
        await _repo.reset_usage(db_session, usage, next_reset_at=next_reset, now=now)

    next_reset_at = _compute_next_reset(window, now) if usage is None else None
    updated = await _repo.increment_usage(
        db_session,
        organization_id=organization_id,
        quota_type=quota_type,
        amount=amount,
        next_reset_at=next_reset_at,
    )
    return updated.current_value
