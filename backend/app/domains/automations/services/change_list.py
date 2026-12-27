"""What is new, changed, or gone since the last successful run (AU-07, design T4).

The truth is the comparison with the documents the automation saw last time, not a time stamp:
transactions commit out of order, and access changes without a document change.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import func, or_, select

from app.core.config import settings
from app.domains.automations.recipes.base import RunContext, SeenUpdate
from app.domains.automations.schemas.choices import Place
from app.domains.automations.services.places import (
    Facts,
    read_facts,
    read_place,
    resolve_place,
)
from app.domains.automations.services.times import aware
from app.models.automation import AutomationSeenDocument
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.document import Document
from app.models.document_version import DocumentVersion
from app.models.enums import ConnectorConnectionStatus, DocumentStatus

ChangeKind = Literal["new", "changed", "gained"]

FIRST_LOOK = timedelta(days=7)
# Transactions may commit a little later than the time they wrote.
OVERLAP = timedelta(hours=1)
_BATCH = 500
_REMOVED = (
    DocumentStatus.delete_requested.value,
    DocumentStatus.deleting.value,
    DocumentStatus.deleted.value,
    DocumentStatus.retained_by_policy.value,
    DocumentStatus.blocked.value,
    DocumentStatus.quarantined.value,
)


@dataclass(frozen=True)
class Change:
    facts: Facts
    kind: ChangeKind
    at: datetime


@dataclass(frozen=True)
class ChangeList:
    # Newest first.
    items: tuple[Change, ...]
    checked: int
    # ``None``: not counted, because the place has too many documents.
    removed: int | None
    seen: SeenUpdate | None
    # Only for places without a memory: what was told in the overlap of the times.
    told: dict[str, str] = field(default_factory=dict)

    def leave_out(self, document_ids: set[UUID]) -> ChangeList:
        """Forget that these were seen, so that the next run looks at them again."""
        kept = self.told | {}
        for document_id in document_ids:
            kept.pop(str(document_id), None)
        if self.seen is None:
            return replace(self, told=kept)
        markers = {k: v for k, v in self.seen.markers.items() if k not in document_ids}
        return replace(self, seen=SeenUpdate(markers), told=kept)


@dataclass
class _Times:
    """Versions from before AU-01 have no time."""

    first: datetime | None
    # When the present text was indexed; a reindex of the same text does not count.
    text_at: datetime | None = None
    texts: int = 0
    text_hash: str | None = None


async def _indexed_times(ctx: RunContext, document_ids: list[UUID]) -> dict[UUID, _Times]:
    found: dict[UUID, _Times] = {}
    for start in range(0, len(document_ids), _BATCH):
        async with ctx.sessions() as session:
            rows = await session.execute(
                select(
                    DocumentVersion.document_id,
                    DocumentVersion.content_hash,
                    DocumentVersion.indexed_at,
                )
                .where(
                    DocumentVersion.organization_id == ctx.organization_id,
                    DocumentVersion.document_id.in_(document_ids[start : start + _BATCH]),
                )
                .order_by(DocumentVersion.document_id, DocumentVersion.version_number)
            )
            for document_id, text_hash, indexed_at in rows.all():
                times = found.setdefault(document_id, _Times(first=indexed_at))
                if not times.texts or text_hash != times.text_hash:
                    times.text_at, times.text_hash = indexed_at, text_hash
                    times.texts += 1
                times.text_at = times.text_at or indexed_at
    return found


def _when(value: datetime | None, facts: Facts) -> datetime:
    return aware(value or facts.created_at)


async def _changes(
    ctx: RunContext, candidates: list[Facts], *, since: datetime, before: set[UUID]
) -> list[Change]:
    times = await _indexed_times(ctx, [facts.document_id for facts in candidates])
    changes = []
    for facts in candidates:
        indexed = times.get(facts.document_id, _Times(first=None))
        kind: ChangeKind = "gained"
        if facts.document_id in before:
            kind = "changed"
        elif _when(indexed.first, facts) > since:
            kind = "new"
        changes.append(Change(facts, kind, _when(indexed.text_at, facts)))
    return sorted(changes, key=lambda change: (change.at, str(change.facts.document_id)))[::-1]


async def _remembered(ctx: RunContext) -> dict[UUID, str]:
    async with ctx.sessions() as session:
        rows = await session.execute(
            select(AutomationSeenDocument.document_id, AutomationSeenDocument.marker).where(
                AutomationSeenDocument.organization_id == ctx.organization_id,
                AutomationSeenDocument.automation_id == ctx.automation_id,
            )
        )
        return {row[0]: row[1] for row in rows.all()}


async def _only_away(ctx: RunContext, missing: list[UUID]) -> set[UUID]:
    """Documents that are being indexed again or whose connection has a problem: they will
    come back, so they are neither removed now nor new later."""
    away: set[UUID] = set()
    for start in range(0, len(missing), _BATCH):
        async with ctx.sessions() as session:
            rows = await session.execute(
                select(Document.id)
                .outerjoin(ExternalItem, ExternalItem.id == Document.connector_external_item_id)
                .outerjoin(
                    ConnectorConnection, ConnectorConnection.id == ExternalItem.connection_id
                )
                .where(
                    Document.organization_id == ctx.organization_id,
                    Document.id.in_(missing[start : start + _BATCH]),
                    Document.status.not_in(_REMOVED),
                    or_(
                        Document.status != DocumentStatus.indexed.value,
                        ConnectorConnection.status == ConnectorConnectionStatus.error.value,
                    ),
                )
            )
            away.update(rows.scalars().all())
    return away


async def _first_look(ctx: RunContext, now: dict[UUID, Facts]) -> ChangeList:
    """The first run and previews: the last seven days."""
    since = ctx.now - FIRST_LOOK
    times = await _indexed_times(ctx, list(now))
    items = []
    for document_id, indexed in times.items():
        if indexed.text_at is None or aware(indexed.text_at) <= since:
            continue
        recent = indexed.first is not None and aware(indexed.first) > since
        kind: ChangeKind = "new" if indexed.texts == 1 or recent else "changed"
        items.append(Change(now[document_id], kind, aware(indexed.text_at)))
    items.sort(key=lambda change: (change.at, str(change.facts.document_id)), reverse=True)
    return ChangeList(
        items=tuple(items),
        checked=len(now),
        removed=0,
        seen=SeenUpdate({key: facts.marker for key, facts in now.items()}),
    )


async def _by_time(ctx: RunContext, ids: list[UUID]) -> ChangeList:
    """Places with very many documents: indexed times, with an overlap and what was told."""
    since = ctx.since or ctx.now - FIRST_LOOK
    start = since - OVERLAP if ctx.since else since
    async with ctx.sessions() as session:
        rows = await session.execute(
            select(DocumentVersion.document_id, func.max(DocumentVersion.indexed_at))
            .where(
                DocumentVersion.organization_id == ctx.organization_id,
                DocumentVersion.indexed_at > start,
            )
            .group_by(DocumentVersion.document_id)
        )
        recent = [row[0] for row in rows.all()]
    inside = set(ids)
    found = await read_facts(
        ctx.sessions,
        principal=ctx.principal,
        organization_id=ctx.organization_id,
        document_ids=[document_id for document_id in recent if document_id in inside],
    )
    told = {str(key): str(value) for key, value in dict(ctx.memory.get("told") or {}).items()}
    fresh = [f for f in found.values() if told.get(str(f.document_id)) != f.marker]
    items = await _changes(ctx, fresh, since=since, before=set())
    return ChangeList(
        # Without a memory "gained" cannot be told from "changed".
        items=tuple(
            replace(item, kind="changed") if item.kind == "gained" else item
            for item in items
            if item.at > start  # not one that was only indexed again
        ),
        checked=len(ids),
        removed=None,
        seen=None,
        told={str(key): facts.marker for key, facts in found.items()},
    )


async def list_changes(ctx: RunContext, place: Place) -> ChangeList:
    ids = await resolve_place(
        ctx.sessions, principal=ctx.principal, organization_id=ctx.organization_id, place=place
    )
    if len(ids) > settings.automation_max_seen_documents:
        return await _by_time(ctx, ids)
    now = await read_place(
        ctx.sessions,
        principal=ctx.principal,
        organization_id=ctx.organization_id,
        place=place,
        document_ids=ids,
    )
    if ctx.since is None:
        return await _first_look(ctx, now)
    before = await _remembered(ctx)
    missing = [document_id for document_id in before if document_id not in now]
    away = await _only_away(ctx, missing)
    candidates = [f for f in now.values() if before.get(f.document_id) != f.marker]
    markers = {key: facts.marker for key, facts in now.items()}
    return ChangeList(
        items=tuple(await _changes(ctx, candidates, since=ctx.since, before=set(before))),
        checked=len(now),
        removed=len(missing) - len(away),
        seen=SeenUpdate(markers | {key: before[key] for key in away}),
    )
