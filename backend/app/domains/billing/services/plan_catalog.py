"""Plan catalogue (``billing_plans``): validation, cached reads, price lookup.

Plans are imported by ``scripts/billing_plans.py``; nothing in the request path writes them.
Reads go through a per-process snapshot cache (``CACHE_TTL_POLICIES_SECONDS``) holding
plain values, never ORM rows, so a snapshot outlives the session that loaded it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.quota.schemas.quota_schemas import QuotaLimitConfig, QuotaType
from app.domains.quota.schemas.stage_limits import UnknownStageError, validate_stage_limits

_repo = BillingRepository()

PLAN_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
Interval = Literal["month", "year"]


class DisplayPrice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_minor: int = Field(ge=0)
    currency: str = Field(pattern=r"^[a-z]{3}$")


class PlanDefinition(BaseModel):
    """One catalogue entry as imported from JSON; rejects unknown keys and quota types."""

    model_config = ConfigDict(extra="forbid")

    plan_key: str = Field(pattern=PLAN_KEY_PATTERN)
    display_name: str = Field(min_length=1, max_length=120)
    is_active: bool = True
    sort_order: int = 0
    quota_limits: dict[str, QuotaLimitConfig] = Field(default_factory=dict)
    stage_limits: dict[str, StrictBool] | None = None
    # {"stripe": {"month": "price_x", "year": "price_y"}}
    provider_prices: dict[str, dict[Interval, str]] = Field(default_factory=dict)
    display_prices: dict[Interval, DisplayPrice] = Field(default_factory=dict)

    @field_validator("quota_limits")
    @classmethod
    def _known_quota_types(cls, value: dict[str, QuotaLimitConfig]) -> dict[str, QuotaLimitConfig]:
        valid = {item.value for item in QuotaType}
        unknown = sorted(set(value) - valid)
        if unknown:
            raise ValueError(f"unknown quota types: {', '.join(unknown)}")
        return value

    @field_validator("stage_limits")
    @classmethod
    def _stage_names(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        # B2 (R09-09): only the optional chat stages that call a model.
        try:
            return cast("dict[str, bool] | None", validate_stage_limits(value))
        except UnknownStageError as exc:
            raise ValueError(f"stage_limits: {exc}") from exc

    def to_row(self) -> dict[str, Any]:
        dumped = self.model_dump(mode="json")
        return dumped


@dataclass(frozen=True)
class PlanSnapshot:
    plan_key: str
    display_name: str
    is_active: bool
    sort_order: int
    quota_limits: dict[str, Any]
    stage_limits: dict[str, bool] | None
    provider_prices: dict[str, dict[str, str]]
    display_prices: dict[str, dict[str, Any]]

    def price_id(self, provider: str, interval: str) -> str | None:
        price = (self.provider_prices.get(provider) or {}).get(interval)
        return price if isinstance(price, str) and price else None


_cache: tuple[float, tuple[PlanSnapshot, ...]] | None = None


def invalidate_cache() -> None:
    global _cache
    _cache = None


async def _all_plans(session: AsyncSession) -> tuple[PlanSnapshot, ...]:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < settings.cache_ttl_policies_seconds:
        return _cache[1]
    rows = await _repo.list_plans(session, active_only=False)
    snapshots = tuple(
        PlanSnapshot(
            plan_key=row.plan_key,
            display_name=row.display_name,
            is_active=bool(row.is_active),
            sort_order=int(row.sort_order or 0),
            quota_limits=dict(row.quota_limits or {}),
            stage_limits=dict(row.stage_limits) if row.stage_limits is not None else None,
            provider_prices={k: dict(v) for k, v in (row.provider_prices or {}).items()},
            display_prices={k: dict(v) for k, v in (row.display_prices or {}).items()},
        )
        for row in rows
    )
    _cache = (now, snapshots)
    return snapshots


async def list_active_plans(session: AsyncSession) -> list[PlanSnapshot]:
    return [plan for plan in await _all_plans(session) if plan.is_active]


async def get_plan(
    session: AsyncSession, plan_key: str, *, include_inactive: bool = False
) -> PlanSnapshot | None:
    """A plan by key; inactive plans only when asked (fallback plans may be hidden)."""
    for plan in await _all_plans(session):
        if plan.plan_key == plan_key and (plan.is_active or include_inactive):
            return plan
    return None


async def plan_for_price(
    session: AsyncSession, *, provider: str, price_id: str | None
) -> tuple[str, str] | None:
    """``(plan_key, interval)`` for a provider price id, across every plan."""
    if not price_id:
        return None
    for plan in await _all_plans(session):
        for interval, candidate in (plan.provider_prices.get(provider) or {}).items():
            if candidate == price_id:
                return plan.plan_key, interval
    return None
