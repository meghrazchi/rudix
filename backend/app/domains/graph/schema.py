"""Enterprise Graph schema: node labels, relationship types, and migration definitions (F280).

Migrations are repeatable — every DDL statement uses IF NOT EXISTS so the runner
can apply the same migration list on every startup without side-effects.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

NODE_LABELS: tuple[str, ...] = (
    "Document",
    "Chunk",
    "Entity",
    "EntityAlias",
    "EntityResolutionDecision",
    "Person",
    "Organization",
    "Customer",
    "Vendor",
    "Product",
    "Project",
    "Policy",
    "Contract",
    "Control",
    "Requirement",
    "Risk",
    "Ticket",
    "System",
    "Process",
    "Obligation",
    # Document relationship graph (R14-01, migration 0005).
    "Collection",
    "Folder",
    "Topic",
)

RELATIONSHIP_TYPES: tuple[str, ...] = (
    "MENTIONS",
    "EVIDENCE_FOR",
    "RELATES_TO",
    "OWNS",
    "COVERS_CONTROL",
    "CONTAINS_OBLIGATION",
    "PROVIDES_SERVICE_TO",
    "SUPERSEDES",
    "AFFECTS",
    "DEPENDS_ON",
)

# Document-level relationship types (R14-01). Kept apart from RELATIONSHIP_TYPES, which is
# the entity-to-entity vocabulary the admin relation API validates against and GraphRAG
# traverses; ``SUPERSEDES`` appears in both (entities and documents can supersede).
DOCUMENT_RELATIONSHIP_TYPES: tuple[str, ...] = (
    "HAS_CHUNK",
    "VERSION_OF",
    "SUPERSEDES",
    "DUPLICATE_OF",
    "NEAR_DUPLICATE_OF",
    "IN_COLLECTION",
    "IN_FOLDER",
    "CHILD_OF",
    "HAS_TOPIC",
    "REFERENCES",
    "SIMILAR_TO",
    "SHARES_ENTITY",
    "CO_CITED_WITH",
    "AMENDS",
    "PART_OF",
    "SHARES_IDENTIFIER",
)
# Types migration 0005 knew; the later ones have their own migration.
_TYPES_0005 = DOCUMENT_RELATIONSHIP_TYPES[:-3]

# Labels whose nodes are keyed by ``(organization_id, <key property>)``. Neo4j Community has
# no node-key constraints (D9): uniqueness is enforced by MERGE on the key, and the
# consistency check reports any duplicate key.
NODE_KEYS: dict[str, str] = {
    "Document": "document_id",
    "Chunk": "chunk_id",
    "Entity": "entity_id",
    "EntityAlias": "alias_id",
    "EntityResolutionDecision": "decision_id",
    "Collection": "collection_id",
    "Folder": "folder_id",
    "Topic": "topic_id",
}

# ---------------------------------------------------------------------------
# Migration definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GraphMigration:
    version: str  # four-digit zero-padded, e.g. "0001"
    description: str
    statements: list[str] = field(default_factory=list)


MIGRATIONS: list[GraphMigration] = [
    GraphMigration(
        version="0001",
        description="Initial node-key constraints and indexes for Document, Chunk, and Entity",
        statements=[
            # --- Uniqueness / node-key constraints ---
            # Each pair of (organization_id, stable_id) must be unique.
            """CREATE CONSTRAINT document_org_document_key IF NOT EXISTS
FOR (d:Document) REQUIRE (d.organization_id, d.document_id) IS NODE KEY""",
            """CREATE CONSTRAINT chunk_org_chunk_key IF NOT EXISTS
FOR (c:Chunk) REQUIRE (c.organization_id, c.chunk_id) IS NODE KEY""",
            """CREATE CONSTRAINT entity_org_entity_key IF NOT EXISTS
FOR (e:Entity) REQUIRE (e.organization_id, e.entity_id) IS NODE KEY""",
            # --- Document indexes ---
            """CREATE INDEX document_workspace_id_idx IF NOT EXISTS
FOR (d:Document) ON (d.workspace_id)""",
            """CREATE INDEX document_source_chunk_id_idx IF NOT EXISTS
FOR (d:Document) ON (d.source_chunk_id)""",
            # --- Chunk indexes ---
            """CREATE INDEX chunk_organization_id_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.organization_id)""",
            """CREATE INDEX chunk_source_document_id_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.source_document_id)""",
            # --- Entity indexes ---
            """CREATE INDEX entity_organization_id_idx IF NOT EXISTS
FOR (e:Entity) ON (e.organization_id)""",
            """CREATE INDEX entity_type_idx IF NOT EXISTS
FOR (e:Entity) ON (e.entity_type)""",
            """CREATE INDEX entity_canonical_name_idx IF NOT EXISTS
FOR (e:Entity) ON (e.canonical_name)""",
            """CREATE INDEX entity_workspace_id_idx IF NOT EXISTS
FOR (e:Entity) ON (e.workspace_id)""",
            """CREATE INDEX entity_external_source_id_idx IF NOT EXISTS
FOR (e:Entity) ON (e.external_source_id)""",
        ],
    ),
    GraphMigration(
        version="0002",
        description="Provenance indexes for Chunk node: workspace_id, page_number, source_connector (F282)",
        statements=[
            """CREATE INDEX chunk_workspace_id_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.workspace_id)""",
            """CREATE INDEX chunk_page_number_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.page_number)""",
            """CREATE INDEX chunk_source_connector_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.source_connector)""",
            """CREATE INDEX extraction_run_id_node_idx IF NOT EXISTS
FOR (r:ExtractionRun) ON (r.run_id)""",
        ],
    ),
    GraphMigration(
        version="0003",
        description=(
            "Relationship property indexes for relation status, relation_id, and confidence (F284). "
            "One index per relationship type is required by Neo4j for relationship property indexes."
        ),
        statements=[
            # relation_id index per typed relationship (needed for GET/PATCH/DELETE by id)
            *[
                f"""CREATE INDEX {rel_type.lower()}_relation_id_idx IF NOT EXISTS
FOR ()-[r:{rel_type}]-() ON (r.relation_id)"""
                for rel_type in (
                    "MENTIONS",
                    "OWNS",
                    "RELATES_TO",
                    "COVERS_CONTROL",
                    "CONTAINS_OBLIGATION",
                    "PROVIDES_SERVICE_TO",
                    "SUPERSEDES",
                    "AFFECTS",
                    "DEPENDS_ON",
                )
            ],
            # status index per typed relationship (needed for list-by-status filter)
            *[
                f"""CREATE INDEX {rel_type.lower()}_status_idx IF NOT EXISTS
FOR ()-[r:{rel_type}]-() ON (r.status)"""
                for rel_type in (
                    "MENTIONS",
                    "OWNS",
                    "RELATES_TO",
                    "COVERS_CONTROL",
                    "CONTAINS_OBLIGATION",
                    "PROVIDES_SERVICE_TO",
                    "SUPERSEDES",
                    "AFFECTS",
                    "DEPENDS_ON",
                )
            ],
        ],
    ),
    GraphMigration(
        version="0004",
        description="Entity alias and manual resolution decision support (F285).",
        statements=[
            """CREATE CONSTRAINT entity_alias_org_alias_key IF NOT EXISTS
FOR (a:EntityAlias) REQUIRE (a.organization_id, a.alias_id) IS NODE KEY""",
            """CREATE CONSTRAINT entity_resolution_decision_org_decision_key IF NOT EXISTS
FOR (d:EntityResolutionDecision) REQUIRE (d.organization_id, d.decision_id) IS NODE KEY""",
            """CREATE INDEX entity_normalized_name_idx IF NOT EXISTS
FOR (e:Entity) ON (e.normalized_name)""",
            """CREATE INDEX entity_resolution_status_idx IF NOT EXISTS
FOR (e:Entity) ON (e.resolution_status)""",
            """CREATE INDEX entity_alias_normalized_name_idx IF NOT EXISTS
FOR (a:EntityAlias) ON (a.normalized_name)""",
            """CREATE INDEX entity_alias_source_external_id_idx IF NOT EXISTS
FOR (a:EntityAlias) ON (a.source_external_id)""",
            """CREATE INDEX entity_alias_chunk_id_idx IF NOT EXISTS
FOR (a:EntityAlias) ON (a.chunk_id)""",
            """CREATE INDEX entity_resolution_decision_kind_idx IF NOT EXISTS
FOR (d:EntityResolutionDecision) ON (d.decision_kind)""",
            """CREATE INDEX entity_resolution_decision_target_idx IF NOT EXISTS
FOR (d:EntityResolutionDecision) ON (d.target_entity_id)""",
        ],
    ),
    GraphMigration(
        version="0005",
        description=(
            "Document relationship graph (R14-01): Collection, Folder and Topic key indexes, "
            "Chunk (organization_id, source_document_id), relation_id per document "
            "relationship type, and the entity_name_ft and document_title_ft full-text "
            "indexes. Community-compatible: plain indexes only, uniqueness by MERGE (D9)."
        ),
        statements=[
            # --- Key indexes for the new labels (composite range indexes) ---
            # Document and Chunk keys come from 0001 (node key, or the composite index the
            # runner creates on Community).
            """CREATE INDEX collection_org_collection_idx IF NOT EXISTS
FOR (n:Collection) ON (n.organization_id, n.collection_id)""",
            """CREATE INDEX folder_org_folder_idx IF NOT EXISTS
FOR (n:Folder) ON (n.organization_id, n.folder_id)""",
            """CREATE INDEX topic_org_topic_idx IF NOT EXISTS
FOR (n:Topic) ON (n.organization_id, n.topic_id)""",
            # --- Chunks of one document (HAS_CHUNK sync, delete, orphan check) ---
            """CREATE INDEX chunk_org_source_document_idx IF NOT EXISTS
FOR (c:Chunk) ON (c.organization_id, c.source_document_id)""",
            # --- relation_id per document relationship type (SUPERSEDES exists from 0003;
            # the same name and schema make its statement a no-op) ---
            *[
                f"""CREATE INDEX {rel_type.lower()}_relation_id_idx IF NOT EXISTS
FOR ()-[r:{rel_type}]-() ON (r.relation_id)"""
                for rel_type in _TYPES_0005
            ],
            # --- Full-text lookup; queries add the organization_id predicate afterwards ---
            """CREATE FULLTEXT INDEX entity_name_ft IF NOT EXISTS
FOR (n:Entity|EntityAlias) ON EACH [n.canonical_name, n.normalized_name]""",
            """CREATE FULLTEXT INDEX document_title_ft IF NOT EXISTS
FOR (d:Document) ON EACH [d.title]""",
        ],
    ),
    GraphMigration(
        version="0006",
        description="relation_id indexes of AMENDS, PART_OF and SHARES_IDENTIFIER",
        statements=[
            f"""CREATE INDEX {rel_type.lower()}_relation_id_idx IF NOT EXISTS
FOR ()-[r:{rel_type}]-() ON (r.relation_id)"""
            for rel_type in DOCUMENT_RELATIONSHIP_TYPES[-3:]
        ],
    ),
]
