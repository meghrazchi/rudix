"""Enterprise graph (Neo4j) and GraphRAG settings."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    field_validator,
)

if TYPE_CHECKING:
    from app.core.config import Settings


class GraphSettings(BaseModel):
    feature_enable_graph_rag: bool = False
    # graph_extraction gates the entity/relation extraction pipeline per org.
    # graph_explorer gates the read-only graph explorer UI per org.
    feature_enable_graph_extraction: bool = False
    feature_enable_graph_explorer: bool = True
    # Enterprise Graph (Neo4j) — F279
    # Set ENTERPRISE_GRAPH_ENABLED=true and configure the bolt URI + credentials to activate.
    # When disabled, all upload/chat/RAG flows operate normally without Neo4j.
    # WARNING: neo4j_password is sensitive — never log or return it in API responses.
    enterprise_graph_enabled: bool = False
    neo4j_uri: str | None = Field(default=None, max_length=255)
    # None = run graph migrations at API startup in development/test only.
    graph_migrations_on_startup: bool | None = None
    neo4j_username: str | None = Field(default=None, max_length=128)
    neo4j_password: SecretStr | None = None
    neo4j_database: str = Field(default="neo4j", min_length=1, max_length=128)
    neo4j_connection_timeout_seconds: float = Field(default=5.0, ge=0.1, le=60.0)
    neo4j_query_timeout_seconds: float = Field(default=10.0, ge=0.1, le=120.0)
    neo4j_max_connection_pool_size: int = Field(default=50, ge=1, le=500)
    # Entity extraction pipeline (F283): LLM-based entity extraction from document chunks.
    # Requires enterprise_graph_enabled=true. Set FEATURE_ENABLE_ENTITY_EXTRACTION=true to activate.
    # strict_mode=true aborts the document pipeline on extraction failure (default: continue).
    feature_enable_entity_extraction: bool = False
    entity_extraction_batch_size: int = Field(default=10, ge=1, le=50)
    entity_extraction_strict_mode: bool = False
    entity_extraction_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    entity_extraction_max_retries: int = Field(default=2, ge=0, le=5)
    # R14-04: model of entity and relation extraction. ``default`` keeps the deployment's
    # default chat provider and model; ``utility`` uses the organization's utility profile
    # (R12-02, which falls back to its chat profile). Both run on the organization's own key
    # when it has one (R11-07).
    graph_extraction_model_profile: Literal["default", "utility"] = "default"
    # Entity resolution and canonicalization (F285): merges aliases and source
    # mentions into canonical records when the confidence threshold is met.
    # Requires enterprise_graph_enabled=true. Remains off by default.
    feature_enable_entity_resolution: bool = False
    entity_resolution_auto_merge_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    entity_resolution_review_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    # Relation extraction pipeline (F284): LLM-based relation extraction, runs after entity
    # extraction. Requires enterprise_graph_enabled=true and feature_enable_entity_extraction=true.
    # confidence_threshold: relations below this value receive status=low_confidence.
    # review_mode: when true, all relations start as unverified regardless of confidence.
    # strict_mode: when true, pipeline fails on extraction error (default: continue).
    feature_enable_relation_extraction: bool = False
    relation_extraction_batch_size: int = Field(default=10, ge=1, le=50)
    relation_extraction_strict_mode: bool = False
    relation_extraction_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    relation_extraction_max_retries: int = Field(default=2, ge=0, le=5)
    relation_confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    relation_extraction_review_mode: bool = False
    graph_rag_max_hops: int = Field(default=2, ge=1, le=5)
    graph_rag_max_related_entities: int = Field(default=8, ge=1, le=50)
    graph_rag_max_chunks: int = Field(default=5, ge=1, le=50)
    graph_rag_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    graph_rag_relation_type_allowlist: list[str] = Field(
        default_factory=lambda: [
            "RELATES_TO",
            "OWNS",
            "COVERS_CONTROL",
            "CONTAINS_OBLIGATION",
            "PROVIDES_SERVICE_TO",
            "SUPERSEDES",
            "AFFECTS",
            "DEPENDS_ON",
        ]
    )
    # Relations between documents (versions, copies, references, amendments, tickets and their
    # files), stored in PostgreSQL. No model call and no Neo4j: ``ENTERPRISE_GRAPH_ENABLED``
    # adds entities, similarity and a copy of the relations in Neo4j.
    document_relations_enabled: bool = True
    # Use them in chat: prefer the current version, leave out copies, and bring in the
    # amendment or the attached file. The context never grows beyond what retrieval selected.
    chat_relation_context_enabled: bool = True
    # Documents indexed before relations existed are filled in by the repair task, per run.
    graph_relations_catch_up_batch_size: int = Field(default=500, ge=1, le=5000)
    # Document relationship graph (1.4.0, R14-03): metadata relations, no model calls.
    # Event-driven syncs (collection, taxonomy, trust, version, connector move, citations)
    # are collapsed to at most one per document per debounce interval (seconds).
    graph_relations_debounce_seconds: int = Field(default=300, ge=10, le=86_400)
    # Most documents one event may re-sync; the rest are left to the next sync or backfill.
    graph_relations_event_max_documents: int = Field(default=200, ge=1, le=5000)
    # Chunk-hash overlap (shared / larger document) from which two documents are near duplicates.
    graph_near_duplicate_threshold: float = Field(default=0.8, ge=0.1, le=1.0)
    # Documents with fewer text chunks than this are never compared for near duplicates.
    graph_near_duplicate_min_chunks: int = Field(default=3, ge=1, le=1000)
    # Answers that cite both documents before they count as co-cited.
    graph_co_citation_min_count: int = Field(default=2, ge=1, le=1000)
    # Cap on the relations one builder returns for one document (strongest first).
    graph_relations_max_per_builder: int = Field(default=50, ge=1, le=500)
    # References from text (R14-05). Identifier patterns (regular expressions) find document
    # numbers such as "POL-1234" in the text and in file names; a JSON array in the
    # environment. No model call unless ``graph_reference_utility_resolution`` is on.
    graph_references_enabled: bool = True
    graph_reference_identifier_patterns: list[str] = Field(
        default_factory=lambda: [r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b"]
    )
    # Characters of a document's chunks scanned for references, and mentions kept per scan.
    graph_reference_max_text_chars: int = Field(default=500_000, ge=1_000, le=5_000_000)
    graph_reference_max_mentions: int = Field(default=200, ge=1, le=2000)
    # Documents of the organization read to match titles and identifiers (most recent first).
    graph_reference_max_index_documents: int = Field(default=20_000, ge=100, le=200_000)
    # Hyperlinks kept per document at extraction.
    graph_reference_max_links: int = Field(default=200, ge=1, le=2000)
    # Optional: the organization's utility model picks among ambiguous matches.
    graph_reference_utility_resolution: bool = False
    graph_reference_utility_max_calls: int = Field(default=5, ge=1, le=50)
    graph_reference_utility_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    # Similarity relations (R14-06). One mean vector per document is stored in the Qdrant
    # collection ``GRAPH_DOCUMENT_VECTORS_COLLECTION`` (suffixed with the vector size when it
    # differs from QDRANT_VECTOR_SIZE); every search carries the organization filter.
    graph_similarity_enabled: bool = True
    graph_document_vectors_collection: str = Field(
        default="document_vectors", min_length=2, max_length=100, pattern=r"^[A-Za-z0-9_\-]+$"
    )
    graph_similar_top_k: int = Field(default=5, ge=1, le=50)
    graph_similar_min_score: float = Field(default=0.8, ge=0.0, le=1.0)
    # Neighbours searched = top_k x factor; those past top_k are kept only when the document
    # is in their own top_k, so the symmetric edge set does not flip between two syncs.
    graph_similar_candidate_factor: int = Field(default=3, ge=1, le=10)
    # Chunk vectors averaged per document (a longer document uses its first chunks).
    graph_similar_max_chunks: int = Field(default=500, ge=1, le=5000)
    # SHARES_ENTITY: distinct entities two documents must share, and the cap per document.
    graph_shares_entity_min_entities: int = Field(default=3, ge=1, le=1000)
    graph_shares_entity_max_per_document: int = Field(default=25, ge=1, le=500)
    # Entities listed on the relation (``top_entity_ids``).
    graph_shares_entity_top_entities: int = Field(default=5, ge=1, le=25)
    # Repair task: documents whose last relation sync failed are re-queued.
    graph_similarity_repair_interval_seconds: int = Field(default=3600, ge=300, le=604_800)
    graph_similarity_repair_batch_size: int = Field(default=50, ge=1, le=1000)
    # Reads (R14-07). Relations below this confidence are not traversed (REFERENCES
    # candidates are stored at 0.4, so only resolved matches are followed by default).
    graph_relation_min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    # Server-side cap on the related documents and neighbourhood nodes one read returns.
    graph_relation_query_max_limit: int = Field(default=50, ge=1, le=200)
    # Age (days since the relation last changed) at which its recency factor is one half.
    graph_relation_recency_days: int = Field(default=180, ge=1, le=3650)
    # Redis cache of related-document reads; keyed by document, types, permission
    # fingerprint and the document's graph version. 0 turns the cache off.
    graph_relation_cache_ttl_seconds: int = Field(default=300, ge=0, le=86_400)
    # GraphRAG seed lookup: ``fulltext`` uses the entity_name_ft index (graph migration
    # 0005) and falls back to ``contains`` when the index query fails.
    graph_entity_lookup_mode: Literal["fulltext", "contains"] = "fulltext"
    # The graph retrieval branch opens its own Postgres session and runs concurrently with
    # vector and keyword search; false keeps it on the caller's session after them.
    graph_retrieval_concurrent: bool = True
    # Document relation API (R14-08). Readable documents (policy engine) passed to the graph
    # traversal for a non-admin caller; documents past the cap are left out (fail closed).
    graph_relation_readable_max_documents: int = Field(default=5000, ge=1, le=50_000)
    # Relation backfill (R14-08 start, R14-10 progress): documents queued per batch and the
    # pause before the next batch, so one organization cannot flood the graph queue.
    graph_backfill_batch_size: int = Field(default=100, ge=1, le=1000)
    graph_backfill_delay_seconds: int = Field(default=10, ge=1, le=3600)
    # R14-10: how long the progress of the latest backfill job is kept for the status page.
    graph_backfill_progress_ttl_seconds: int = Field(default=604_800, ge=60, le=2_592_000)
    # Related-document expansion of the chat context (R14-09; on per RAG profile with
    # ``graph_document_expansion``): distinct top documents used as seeds, relations read
    # per seed, and chunks taken from one related document.
    graph_document_expansion_seed_documents: int = Field(default=3, ge=1, le=10)
    graph_document_expansion_relations_per_seed: int = Field(default=5, ge=1, le=20)
    graph_document_expansion_chunks_per_document: int = Field(default=2, ge=1, le=5)
    # Graph observability alert thresholds (F291).
    # Admins can override these via environment variables to tune alerting sensitivity.
    # extraction_failure_rate_max: fraction of extraction runs that must fail to trigger an alert.
    # query_failure_rate_max: fraction of GraphRAG queries that must fail to trigger an alert.
    # graphrag_fallback_rate_max: fraction of GraphRAG queries that fall back to standard RAG.
    # low_confidence_entity_rate_max: fraction of entities with confidence < 0.5.
    # query_latency_ms_max: p95 GraphRAG latency ceiling in milliseconds.
    graph_alert_extraction_failure_rate_max: float = Field(default=0.2, ge=0.0, le=1.0)
    graph_alert_query_failure_rate_max: float = Field(default=0.1, ge=0.0, le=1.0)
    graph_alert_graphrag_fallback_rate_max: float = Field(default=0.3, ge=0.0, le=1.0)
    graph_alert_low_confidence_entity_rate_max: float = Field(default=0.3, ge=0.0, le=1.0)
    graph_alert_query_latency_ms_max: float = Field(default=2000.0, ge=0.0)

    @field_validator("graph_rag_relation_type_allowlist", mode="before")
    @classmethod
    def validate_graph_rag_relation_types(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw_items = [item.strip() for item in value.split(",")]
        elif isinstance(value, list):
            raw_items = [str(item).strip() for item in value]
        else:
            raise ValueError(
                "graph_rag_relation_type_allowlist must be a comma-separated string or list"
            )

        normalized: list[str] = []
        for relation_type in raw_items:
            if not relation_type:
                continue
            upper = relation_type.upper()
            if upper not in normalized:
                normalized.append(upper)
        if not normalized:
            raise ValueError("graph_rag_relation_type_allowlist must contain at least one value")
        return normalized

    @field_validator("graph_reference_identifier_patterns")
    @classmethod
    def validate_reference_identifier_patterns(cls, value: list[str]) -> list[str]:
        if len(value) > 10:
            raise ValueError("graph_reference_identifier_patterns holds at most 10 patterns")
        for pattern in value:
            if not pattern or len(pattern) > 200:
                raise ValueError("an identifier pattern must be 1 to 200 characters")
            try:
                compiled = re.compile(pattern)
            except re.error as exc:
                raise ValueError("an identifier pattern is not a valid regular expression") from exc
            if compiled.search("") is not None:
                raise ValueError("an identifier pattern must not match the empty string")
        return value

    @field_validator("neo4j_uri")
    @classmethod
    def validate_neo4j_uri(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        allowed = ("bolt://", "neo4j://", "bolt+s://", "neo4j+s://", "bolt+ssc://", "neo4j+ssc://")
        if not any(cleaned.lower().startswith(scheme) for scheme in allowed):
            raise ValueError(
                "neo4j_uri must start with bolt://, neo4j://, bolt+s://, or neo4j+s://"
            )
        return cleaned


def document_relations_on(settings: Settings) -> bool:
    """Relations between documents are built and read (in PostgreSQL, Neo4j, or both)."""
    return settings.document_relations_enabled or settings.enterprise_graph_enabled


def validate_enterprise_graph(settings: Settings) -> None:
    if settings.enterprise_graph_enabled:
        if not settings.neo4j_uri:
            raise ValueError("neo4j_uri is required when enterprise_graph_enabled=true")
        if not settings.neo4j_username:
            raise ValueError("neo4j_username is required when enterprise_graph_enabled=true")
        if (
            settings.neo4j_password is None
            or not settings._secret_value(settings.neo4j_password).strip()
        ):
            raise ValueError("neo4j_password is required when enterprise_graph_enabled=true")


def validate_graph_rag(settings: Settings) -> None:
    settings.graph_rag_relation_type_allowlist = [
        relation_type.strip().upper()
        for relation_type in settings.graph_rag_relation_type_allowlist
        if relation_type.strip()
    ]
    if not settings.graph_rag_relation_type_allowlist:
        raise ValueError("graph_rag_relation_type_allowlist must contain at least one value")
