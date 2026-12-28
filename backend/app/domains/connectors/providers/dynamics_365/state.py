"""The cursor of a pass: small tasks, worked through in order.

A cursor is plain JSON with everything the next page needs, so a pass continues after a restart
or a long wait. It holds ids and links, never text. The cursor of a finished pass starts the
next delta.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.domains.connectors.providers.dynamics_365.tables import NOTES_KIND, Plan

VERSION = 1
# A record can be committed some minutes after the time it is stamped with.
OVERLAP = timedelta(minutes=15)
# Dataverse keeps change links for seven days by default.
LINKS_KEPT = timedelta(days=6)
# Deleted notes, records that grow older than the history, and deletions in a table without
# change tracking are not reported, so everything is listed again this often.
FULL_PASS_EVERY = timedelta(hours=24)

# mark: walk a table once to get its change link; list: every record; changes: from the change
# link; modified: by time, for a table without change tracking; notes: records of new notes.
TaskKind = Literal["mark", "list", "changes", "modified", "notes"]
Task = tuple[TaskKind, str]


def iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class PassState:
    mode: Literal["full", "delta"]
    signature: str
    started_at: str
    # When everything was last listed.
    listed_at: str
    # Changes since then are asked for by time.
    since: str
    # The oldest case or opportunity, fixed until the next full pass; None keeps everything.
    cutoff: str | None = None
    plans: dict[str, Plan] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    known: dict[str, int] = field(default_factory=dict)
    gone: dict[str, int] = field(default_factory=dict)
    tasks: tuple[Task, ...] = ()
    # The query of the next page of the current task: "" is the first, None is after the last.
    following: str | None = ""
    # Ids (with their kind) that were found but not read yet.
    pending: tuple[tuple[str, str], ...] = ()

    @property
    def task(self) -> Task | None:
        return self.tasks[0] if self.tasks else None

    def moved(self, following: str | None, pending: tuple[tuple[str, str], ...]) -> PassState:
        """Past one page, and to the next task when nothing of this one is left."""
        if following is None and not pending:
            return replace(self, tasks=self.tasks[1:], following="", pending=())
        return replace(self, following=following, pending=pending)

    def counted(self, field_name: Literal["known", "gone"], kind: str, more: int) -> PassState:
        counts: dict[str, int] = getattr(self, field_name)
        new = {**counts, kind: counts.get(kind, 0) + more}
        return replace(self, known=new) if field_name == "known" else replace(self, gone=new)

    def to_cursor(self) -> dict[str, Any]:
        return {
            "v": VERSION,
            **asdict(self),
            "plans": {kind: plan.to_dict() for kind, plan in self.plans.items()},
            "tasks": [list(task) for task in self.tasks],
            "pending": [list(entry) for entry in self.pending],
        }

    @classmethod
    def from_cursor(cls, cursor: Mapping[str, Any]) -> PassState | None:
        """None for a cursor of another kind or version."""
        if cursor.get("v") != VERSION:
            return None
        values = {key: value for key, value in cursor.items() if key != "v"}
        values["plans"] = {k: Plan.from_dict(plan) for k, plan in values["plans"].items()}
        values["tasks"] = tuple(tuple(task) for task in values["tasks"])
        values["pending"] = tuple(tuple(entry) for entry in values["pending"])
        return cls(**values)


def start_full(plans: dict[str, Plan], signature: str, months: int, now: datetime) -> PassState:
    kinds = [kind for kind in plans if kind != NOTES_KIND]
    # The change link comes first: what changes during the listing is then in the next delta.
    tasks: list[Task] = []
    for kind in kinds:
        if plans[kind].tracked:
            tasks.append(("mark", kind))
        tasks.append(("list", kind))
    return PassState(
        mode="full",
        signature=signature,
        started_at=iso(now),
        listed_at=iso(now),
        since=iso(now),
        cutoff=iso(now - timedelta(days=30 * months)) if months else None,
        plans=plans,
        tasks=tuple(tasks),
    )


def start_delta(
    previous: PassState | None, plans: dict[str, Plan], signature: str, now: datetime
) -> PassState | None:
    """Changes since the last pass; None when they cannot show everything that has to go."""
    if (
        previous is None
        or previous.tasks
        or previous.signature != signature
        or {kind: plan.digest for kind, plan in previous.plans.items()}
        != {kind: plan.digest for kind, plan in plans.items()}
        or now - datetime.fromisoformat(previous.started_at) > LINKS_KEPT
    ):
        return None
    tasks: list[Task] = [
        ("changes" if kind in previous.links else "modified", kind)
        for kind in plans
        if kind != NOTES_KIND
    ]
    if NOTES_KIND in plans:
        tasks.append(("notes", NOTES_KIND))
    return replace(
        previous,
        mode="delta",
        started_at=iso(now),
        since=iso(datetime.fromisoformat(previous.started_at) - OVERLAP),
        plans=plans,
        gone={},
        tasks=tuple(tasks),
        following="",
        pending=(),
    )


def is_listing_due(state: PassState, now: datetime) -> bool:
    return now - datetime.fromisoformat(state.listed_at) >= FULL_PASS_EVERY
