"""Graph consistency report (R14-01).

Neo4j Community has no node-key constraints (D9): every write MERGEs on the node key, and
this report counts what MERGE alone cannot prevent: keys held by more than one node, nodes
left without their owner, and edges that join two organizations. Counts only; no ids, names
or text.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, computed_field


class GraphConsistencyReport(BaseModel):
    organization_id: str | None = Field(
        default=None, description="Organization checked; null when every organization was."
    )
    checked: bool = Field(description="False when the graph was unavailable or a query failed.")
    duplicate_keys: dict[str, int] = Field(
        default_factory=dict,
        description="Per label: keys (organization_id, key) held by more than one node.",
    )
    orphans: dict[str, int] = Field(
        default_factory=dict,
        description=(
            "chunks_without_document: Chunk whose source_document_id has no Document node; "
            "aliases_without_entity: EntityAlias with no HAS_ALIAS from an Entity; "
            "chunks_without_edges: Chunk with no relationship at all."
        ),
    )
    cross_organization_edges: int = Field(
        default=0,
        description="Relationships whose endpoints, or the relationship itself, disagree on "
        "organization_id.",
    )
    detail: str | None = Field(default=None, description="Safe reason when checked is false.")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def consistent(self) -> bool:
        return (
            self.checked
            and not any(self.duplicate_keys.values())
            and not any(self.orphans.values())
            and self.cross_organization_edges == 0
        )
