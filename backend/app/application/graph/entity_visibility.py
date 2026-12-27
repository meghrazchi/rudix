"""Quoted text of a graph entry is shown only to people who may open its documents."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.permission_fingerprint import readable_document_ids
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.services.document_access import bypasses_document_policy

_PRIVATE_SUMMARY = {
    "alias_count": "aliases",
    "evidence_count": "evidence",
    "connected_document_count": "connected_documents",
}


def _uuids(values: set[str]) -> list[UUID]:
    found: list[UUID] = []
    for value in sorted(values):
        try:
            found.append(UUID(value))
        except ValueError:
            continue
    return found


def _source(item: Mapping[str, Any]) -> str | None:
    value = item.get("source_document_id") or item.get("document_id")
    return str(value) if value else None


async def visible_entity_detail(
    session: AsyncSession, *, principal: AuthenticatedPrincipal, detail: dict[str, Any]
) -> dict[str, Any]:
    """The detail without aliases, evidence and documents the caller may not open.

    Relations stay, as in the relation list, but lose the properties that quote such a
    document.
    """
    if bypasses_document_policy(principal):
        return detail
    listed = ("aliases", "evidence", "connected_documents")
    sources = {_source(item) for key in listed for item in detail[key]}
    sources |= {_source(relation.get("properties") or {}) for relation in detail["relationships"]}
    wanted = _uuids({source for source in sources if source is not None})
    readable = await readable_document_ids(
        session,
        principal=principal,
        organization_id=UUID(str(principal.organization_id)),
        user_id=UUID(principal.user_id),
        user_roles=list(principal.roles),
        max_documents=max(len(wanted), 1),
        only_ids=wanted,
    )
    allowed: set[str | None] = {None, *(readable or ())}
    shown = dict(detail)
    for key in listed:
        shown[key] = [item for item in detail[key] if _source(item) in allowed]
    shown["relationships"] = [
        relation
        if _source(relation.get("properties") or {}) in allowed
        else {**relation, "properties": {}}
        for relation in detail["relationships"]
    ]
    shown["summary"] = {
        **detail["summary"],
        **{count: len(shown[key]) for count, key in _PRIVATE_SUMMARY.items()},
    }
    return shown
