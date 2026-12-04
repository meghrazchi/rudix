"""Per-type counts of the document relations of one organization (R14-08).

One read, anchored on the organization's ``Document`` nodes and bound to it on the
relationship too. Each relation is stored once (from its start node), so counting outgoing
edges counts every relation once. ``max(updated_at)`` is the last time a relation changed.
Fails as ``GraphReadFailed`` (never zero counts) like the other relation reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from uuid import UUID

from app.domains.graph.repositories.document_relation_queries import _run
from app.domains.graph.schemas.document_relation_reads import DOCUMENT_TO_DOCUMENT_TYPES


@dataclass(frozen=True)
class RelationCounts:
    by_type: dict[str, int]
    last_changed_at: str | None


@cache
def relation_counts_cypher() -> str:
    pattern = "|".join(t.value for t in DOCUMENT_TO_DOCUMENT_TYPES)
    return (
        "MATCH (a:Document {organization_id: $organization_id})"
        f"-[r:{pattern}]->(b:Document {{organization_id: $organization_id}})\n"
        "WHERE r.organization_id = $organization_id\n"
        "RETURN type(r) AS relation_type, count(r) AS count, max(r.updated_at) AS last_changed_at"
    )


async def relation_counts(organization_id: UUID | str) -> RelationCounts:
    org = str(organization_id)
    records = await _run(
        "relation_counts", org, [(relation_counts_cypher(), {"organization_id": org})]
    )
    rows = records[0] if records else []
    by_type = {str(row["relation_type"]): int(row["count"]) for row in rows}
    stamps = [str(row["last_changed_at"]) for row in rows if row.get("last_changed_at")]
    return RelationCounts(by_type=by_type, last_changed_at=max(stamps) if stamps else None)
