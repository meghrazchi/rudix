"""Comparisons that gate dropping a retired vector index generation (R10-02).

``lifecycle_service.drop_retired`` deletes a retired generation's collection only when the
active generation can serve every query the retired one could. For each due retired
generation three checks run, and all must pass:

1. ``active_verified``: an active generation exists, its state is ``active``, it has no
   ``error_code``, and either its recorded verification passed (``indexed_points`` equal
   to ``expected_points``) or a live comparison passes now (exact point count of the active
   index versions equal to the embeddable chunk rows in PostgreSQL). Adopted generations
   were never verified by ``verify``; the live comparison covers them.
2. ``point_ratio``: the active collection's exact point count is at least ``min_ratio``
   (default 0.98) of the retired generation's count: its current collection count when the
   collection still exists, else its last recorded ``indexed_points``.
3. ``active_fresh``: the active generation's last write or verification (the newest of
   ``activated_at``, ``updated_at`` and the newest ``indexed_at`` of its documents) is at
   or after the retired generation's retire time (``retire_after`` minus
   ``QDRANT_RETIRED_GRACE_HOURS``). A swap sets both from the same clock reading.

A failed check refuses that generation only; the others are still considered. Values are
counts, timestamps and generation numbers only: never point payloads or document text.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.domains.vector_index.repositories import generations as repo
from app.domains.vector_index.services import qdrant_ops
from app.models.vector_index import VectorIndexGeneration

DEFAULT_MIN_RATIO = 0.98


@dataclass(frozen=True)
class DropCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class DropDecision:
    generation: int
    collection: str
    checks: list[DropCheck] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return bool(self.checks) and all(check.passed for check in self.checks)

    @property
    def failed(self) -> list[str]:
        return [check.name for check in self.checks if not check.passed]

    def as_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "collection": self.collection,
            "allowed": self.allowed,
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail} for c in self.checks
            ],
        }


@dataclass(frozen=True)
class ActiveEvidence:
    generation: int
    state: str
    error_code: str | None
    recorded_expected: int | None
    recorded_indexed: int | None
    live_expected: int | None
    live_indexed: int | None
    total_points: int | None
    last_activity: datetime | None

    @property
    def recorded_passed(self) -> bool:
        return self.recorded_indexed is not None and self.recorded_indexed == (
            self.recorded_expected
        )

    @property
    def live_passed(self) -> bool:
        return self.live_indexed is not None and self.live_indexed == self.live_expected


@dataclass(frozen=True)
class RetiredEvidence:
    generation: int
    collection: str
    recorded_points: int | None
    current_points: int | None
    retired_at: datetime | None

    @property
    def baseline_points(self) -> int | None:
        return self.current_points if self.current_points is not None else self.recorded_points


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def retired_at(row: VectorIndexGeneration, *, grace_hours: int) -> datetime | None:
    """When the generation was retired: ``retire_after`` minus the grace period."""
    retire_after = aware(row.retire_after)
    return None if retire_after is None else retire_after - timedelta(hours=grace_hours)


def check_active_verified(active: ActiveEvidence | None) -> DropCheck:
    if active is None:
        return DropCheck("active_verified", False, "no active generation")
    if active.state != "active" or active.error_code is not None:
        return DropCheck(
            "active_verified",
            False,
            f"generation {active.generation} state={active.state} "
            f"error_code={active.error_code or 'none'}",
        )
    if active.recorded_passed:
        return DropCheck(
            "active_verified",
            True,
            f"generation {active.generation} recorded {active.recorded_indexed}"
            f"/{active.recorded_expected} points",
        )
    detail = (
        f"generation {active.generation} live {active.live_indexed}/{active.live_expected} points"
    )
    return DropCheck("active_verified", active.live_passed, detail)


def check_point_ratio(
    active: ActiveEvidence | None, retired: RetiredEvidence, *, min_ratio: float
) -> DropCheck:
    baseline = retired.baseline_points
    current = None if active is None else active.total_points
    if current is None:
        return DropCheck("point_ratio", False, "active point count unavailable")
    if baseline is None:
        return DropCheck("point_ratio", False, "retired point count unavailable")
    passed = current >= baseline * min_ratio
    return DropCheck(
        "point_ratio",
        passed,
        f"active {current} points, retired {baseline} points, min ratio {min_ratio:g}",
    )


def check_active_fresh(active: ActiveEvidence | None, retired: RetiredEvidence) -> DropCheck:
    last = None if active is None else aware(active.last_activity)
    since = aware(retired.retired_at)
    if last is None or since is None:
        return DropCheck("active_fresh", False, "activity or retire time unknown")
    return DropCheck(
        "active_fresh",
        last >= since,
        f"active last write {last.isoformat()}, retired at {since.isoformat()}",
    )


def evaluate(
    active: ActiveEvidence | None, retired: RetiredEvidence, *, min_ratio: float
) -> DropDecision:
    return DropDecision(
        generation=retired.generation,
        collection=retired.collection,
        checks=[
            check_active_verified(active),
            check_point_ratio(active, retired, min_ratio=min_ratio),
            check_active_fresh(active, retired),
        ],
    )


def validate_min_ratio(value: float) -> float:
    if not 0 < value <= 1:
        raise ValueError("min_ratio must be greater than 0 and at most 1")
    return value


async def load_active_evidence(
    active: VectorIndexGeneration | None,
    *,
    maintenance: Callable[[], Any],
    index_versions: Sequence[str] | None = None,
) -> ActiveEvidence | None:
    """Counts and timestamps of the active generation (cross-tenant maintenance reads)."""
    if active is None:
        return None
    versions = list(index_versions or settings.active_index_versions)
    async with maintenance() as session:
        live_expected = await repo.expected_points(session, index_versions=versions)
        last_indexed = await repo.last_indexed_at(session, generation_id=active.id)
        await session.rollback()
    total = await qdrant_ops.collection_point_count(active.collection_name)
    live_indexed = None
    if total is not None:
        live_indexed = await qdrant_ops.count_points(
            active.collection_name, index_versions=versions
        )
    moments = [aware(m) for m in (active.activated_at, active.updated_at, last_indexed)]
    known = [m for m in moments if m is not None]
    return ActiveEvidence(
        generation=active.generation,
        state=active.state,
        error_code=active.error_code,
        recorded_expected=active.expected_points,
        recorded_indexed=active.indexed_points,
        live_expected=live_expected,
        live_indexed=live_indexed,
        total_points=total,
        last_activity=max(known) if known else None,
    )


async def load_retired_evidence(row: VectorIndexGeneration) -> RetiredEvidence:
    return RetiredEvidence(
        generation=row.generation,
        collection=row.collection_name,
        recorded_points=row.indexed_points,
        current_points=await qdrant_ops.collection_point_count(row.collection_name),
        retired_at=retired_at(row, grace_hours=settings.qdrant_retired_grace_hours),
    )
