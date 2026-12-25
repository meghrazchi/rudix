"""What a detector needs of the earlier activity of a subject (R19-03).

Every query is scoped to one organization, walks an index of ``ai_activity_events`` by subject
and time, and returns a bounded number of rows. Distinct values and sums are computed in SQL
over the whole window, so the number of unrelated events never changes a result.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.json_lists import json_elements
from app.domains.ai_security.detectors.base import SUCCEEDED, EventFact
from app.domains.ai_security.repositories.detection import COLUMNS, SUBJECT_COLUMNS, fact
from app.domains.ai_security.schemas.activity import as_uuid
from app.models.ai_activity import AiActivityEvent

_EVENT = AiActivityEvent


@dataclass(frozen=True)
class Bound:
    """One subject and the part of its history that counts."""

    subject_id: UUID
    since: datetime
    # Events up to this one were judged in an issue that is closed now.
    after_sequence: int


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    # Column of the subject: ``run``, ``session``, or ``actor``.
    subject: str
    bounds: tuple[Bound, ...]
    kinds: frozenset[str]
    before_sequence: int

    @property
    def column(self) -> ColumnElement[Any]:
        column: ColumnElement[Any] = SUBJECT_COLUMNS[self.subject]
        return column

    def where(self) -> list[ColumnElement[bool]]:
        return [
            _EVENT.organization_id == self.organization_id,
            _EVENT.outcome == SUCCEEDED,
            _EVENT.kind.in_(self.kinds),
            _EVENT.sequence < self.before_sequence,
            # Lets PostgreSQL skip the partitions that are older than every bound.
            _EVENT.occurred_at >= min(bound.since for bound in self.bounds),
            or_(
                *(
                    and_(
                        self.column == bound.subject_id,
                        _EVENT.occurred_at >= bound.since,
                        _EVENT.sequence > bound.after_sequence,
                    )
                    for bound in self.bounds
                )
            ),
        ]


class WindowRepository:
    async def last_seen(
        self, session: AsyncSession, scope: Scope, name: str, *, per_subject: int
    ) -> dict[UUID, dict[UUID, datetime]]:
        """``{subject: {value: when it was last seen}}`` of a list column, newest first."""
        element = json_elements(session, getattr(_EVENT, name))
        seen = (
            select(
                scope.column.label("subject"),
                element.c.value.label("value"),
                func.max(_EVENT.occurred_at).label("at"),
            )
            .select_from(_EVENT)
            .join(element, true())
            .where(*scope.where())
            .group_by(scope.column, element.c.value)
            .subquery()
        )
        position = func.row_number().over(partition_by=seen.c.subject, order_by=seen.c.at.desc())
        ranked = select(seen, position.label("position")).subquery()
        rows = await session.execute(
            select(ranked.c.subject, ranked.c.value, ranked.c.at).where(
                ranked.c.position <= per_subject
            )
        )
        found: dict[UUID, dict[UUID, datetime]] = {}
        for subject, value, at in rows.all():
            identifier = as_uuid(value)
            if identifier is not None:
                found.setdefault(subject, {})[identifier] = at
        return found

    async def larger_than_listed(
        self, session: AsyncSession, scope: Scope, *, per_subject: int
    ) -> dict[UUID, list[tuple[datetime, int]]]:
        """``(when, real document count)`` of events that list only some of their documents."""
        position = func.row_number().over(
            partition_by=scope.column, order_by=_EVENT.document_count.desc()
        )
        ranked = (
            select(
                scope.column.label("subject"),
                _EVENT.occurred_at.label("at"),
                _EVENT.document_count.label("documents"),
                position.label("position"),
            )
            .where(
                *scope.where(),
                _EVENT.document_count > func.json_array_length(_EVENT.document_ids),
            )
            .subquery()
        )
        rows = await session.execute(
            select(ranked.c.subject, ranked.c.at, ranked.c.documents).where(
                ranked.c.position <= per_subject
            )
        )
        found: dict[UUID, list[tuple[datetime, int]]] = {}
        for subject, at, documents in rows.all():
            found.setdefault(subject, []).append((at, documents))
        return found

    async def newest_per_label(
        self, session: AsyncSession, scope: Scope, *, per_subject: int
    ) -> tuple[list[EventFact], set[UUID]]:
        """For each distinct label its newest event, and the subjects with too many labels."""
        element = json_elements(session, _EVENT.scope_label_ids)
        order = (_EVENT.occurred_at.desc(), _EVENT.sequence.desc())
        carrying = (
            select(
                _EVENT.id.label("id"),
                scope.column.label("subject"),
                _EVENT.occurred_at.label("at"),
                func.row_number()
                .over(partition_by=(scope.column, element.c.value), order_by=order)
                .label("position"),
            )
            .select_from(_EVENT)
            .join(element, true())
            .where(*scope.where())
            .subquery()
        )
        newest = (
            select(
                carrying.c.id,
                carrying.c.subject,
                func.row_number()
                .over(partition_by=carrying.c.subject, order_by=carrying.c.at.desc())
                .label("position"),
            )
            .where(carrying.c.position == 1)
            .subquery()
        )
        rows = (
            await session.execute(
                select(newest.c.id, newest.c.subject, newest.c.position).where(
                    newest.c.position <= per_subject + 1
                )
            )
        ).all()
        kept = {row[0] for row in rows if row[2] <= per_subject}
        capped = {row[1] for row in rows if row[2] > per_subject}
        if not kept:
            return [], capped
        stmt = select(*COLUMNS).where(*scope.where(), _EVENT.id.in_(kept))
        found = await session.execute(stmt.order_by(_EVENT.sequence))
        return [fact(row) for row in found.all()], capped

    async def tool_names(self, session: AsyncSession, scope: Scope) -> list[str]:
        """The distinct writing tools of the window."""
        stmt = select(_EVENT.tool_name).distinct()
        stmt = stmt.where(*scope.where(), _EVENT.kind == "tool_write")
        return [name for name in (await session.execute(stmt)).scalars().all() if name]

    async def newest(
        self,
        session: AsyncSession,
        scope: Scope,
        *,
        per_subject: int,
        only: Sequence[ColumnElement[bool]] = (),
    ) -> list[EventFact]:
        """The newest ``per_subject`` matching events of each subject, oldest first."""
        position = func.row_number().over(
            partition_by=scope.column,
            order_by=(_EVENT.occurred_at.desc(), _EVENT.sequence.desc()),
        )
        ranked = (
            select(*COLUMNS, position.label("position")).where(*scope.where(), *only).subquery()
        )
        rows = await session.execute(
            select(ranked).where(ranked.c.position <= per_subject).order_by(ranked.c.sequence)
        )
        return [fact(row) for row in rows.all()]

    async def sensitive_totals(self, session: AsyncSession, scope: Scope) -> tuple[int, bool]:
        """Sum of the findings, and whether any event carries a restricted topic."""
        topics = func.max(func.json_array_length(_EVENT.restricted_topic_ids))
        stmt = select(func.sum(_EVENT.sensitive_finding_count), topics).where(*scope.where())
        findings, longest = (await session.execute(stmt)).one()
        return int(findings or 0), bool(longest)


def named_tools(names: Collection[str]) -> ColumnElement[bool]:
    """Deletes, and writes by one of ``names``."""
    return or_(_EVENT.kind == "tool_delete", _EVENT.tool_name.in_(names))


def carries_documents() -> ColumnElement[bool]:
    return _EVENT.document_count > 0


def carries_labels() -> ColumnElement[bool]:
    return func.json_array_length(_EVENT.scope_label_ids) > 0


def carries_sensitive_content() -> ColumnElement[bool]:
    return or_(
        _EVENT.sensitive_finding_count > 0,
        func.json_array_length(_EVENT.restricted_topic_ids) > 0,
    )
