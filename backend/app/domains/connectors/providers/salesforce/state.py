"""The cursor of a pass: a list of small tasks, worked through in order.

A cursor is plain JSON and holds everything the next page needs, so a pass continues after a
restart or a wait of any length. The cursor left by a finished pass starts the next delta.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.domains.connectors.providers.salesforce.access import parse_time
from app.domains.connectors.providers.salesforce.plan import ObjectPlan

VERSION = 1
# Records can be committed some minutes after the time they are stamped with.
OVERLAP = timedelta(minutes=15)
# Sharing changes do not change a record's time, so all access is read again this often.
RECHECK_EVERY = timedelta(hours=24)
# Salesforce lists deletions for 15 days; one day is kept in reserve.
DELETIONS_KEPT = timedelta(days=14)
# Only these get older than the chosen history.
_WITH_HISTORY = frozenset({"Case", "Opportunity"})

TaskKind = Literal["records", "deleted", "gone"]


@dataclass(frozen=True)
class Task:
    kind: TaskKind
    object_name: str
    since: str | None = None

    @property
    def since_time(self) -> datetime | None:
        return parse_time(self.since) if self.since else None


@dataclass(frozen=True)
class PassState:
    mode: Literal["full", "delta", "done"]
    started_at: str
    # When all access was last read, and up to when deletions are known.
    checked_at: str
    deletions_until: str
    # Oldest record kept, fixed until the next full pass; None keeps everything.
    cutoff: str | None = None
    history_months: int = 0
    languages: tuple[str, ...] = ()
    plans: dict[str, ObjectPlan] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    tasks: tuple[Task, ...] = ()
    step: int = 0
    after: str = ""

    @property
    def task(self) -> Task | None:
        return self.tasks[self.step] if self.step < len(self.tasks) else None

    def moved(self, *, after: str | None, languages: set[str] | None = None) -> PassState:
        """Past one page: on in the same task, or to the next task when ``after`` is None."""
        known = tuple(sorted({*self.languages, *(languages or ())}))
        if after is None:
            return replace(self, step=self.step + 1, after="", languages=known)
        return replace(self, after=after, languages=known)

    def finished(self) -> PassState:
        return replace(self, mode="done", plans={}, tasks=(), step=0, after="")

    def to_cursor(self) -> dict[str, Any]:
        return {"v": VERSION, **asdict(self), "plans": [p.to_dict() for p in self.plans.values()]}

    @classmethod
    def from_cursor(cls, cursor: Mapping[str, Any]) -> PassState | None:
        """None for a cursor of another kind or version."""
        if cursor.get("v") != VERSION:
            return None
        values = {key: value for key, value in cursor.items() if key != "v"}
        plans = [ObjectPlan.from_dict(entry) for entry in values["plans"]]
        values["plans"] = {plan.name: plan for plan in plans}
        values["tasks"] = tuple(Task(**entry) for entry in values["tasks"])
        values["languages"] = tuple(values["languages"])
        return cls(**values)


def _text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _history_start(months: int, now: datetime) -> str | None:
    return _text(now - timedelta(days=round(months * 30.44))) if months else None


def record_floor(name: str, cutoff: str | None) -> str | None:
    return cutoff if name in _WITH_HISTORY else None


def start_full(plans: dict[str, ObjectPlan], months: int, now: datetime) -> PassState:
    cutoff = _history_start(months, now)
    return PassState(
        mode="full",
        started_at=_text(now),
        checked_at=_text(now),
        deletions_until=_text(now),
        cutoff=cutoff,
        history_months=months,
        plans=plans,
        digests={name: plan.digest for name, plan in plans.items()},
        tasks=tuple(Task("records", name, record_floor(name, cutoff)) for name in plans),
    )


def start_delta(
    previous: PassState | None, plans: dict[str, ObjectPlan], months: int, now: datetime
) -> PassState | None:
    """Changes since the last pass; everything again for an object whose rules changed.

    None when changes cannot show everything that has to go: the cursor is not ours, an object
    or a part of the history is no longer wanted, or the list of deletions is too short.
    """
    if (
        previous is None
        or not previous.digests.keys() <= plans.keys()
        or previous.history_months != months
        or parse_time(previous.deletions_until) - OVERLAP < now - DELETIONS_KEPT
    ):
        return None
    recheck = now - parse_time(previous.checked_at) >= RECHECK_EVERY
    changed_since = _text(parse_time(previous.started_at) - OVERLAP)
    deleted_since = _text(parse_time(previous.deletions_until) - OVERLAP)
    tasks: list[Task] = []
    for name, plan in plans.items():
        everything = recheck or previous.digests.get(name) != plan.digest
        floor = record_floor(name, previous.cutoff)
        tasks.append(Task("records", name, floor if everything else changed_since))
        if plan.is_article:
            tasks.append(Task("gone", name, None if everything else changed_since))
        if plan.lists_deleted:
            tasks.append(Task("deleted", name, deleted_since))
    return replace(
        previous,
        mode="delta",
        started_at=_text(now),
        checked_at=_text(now) if recheck else previous.checked_at,
        deletions_until=_text(now),
        plans=plans,
        digests={name: plan.digest for name, plan in plans.items()},
        tasks=tuple(tasks),
        step=0,
        after="",
    )
