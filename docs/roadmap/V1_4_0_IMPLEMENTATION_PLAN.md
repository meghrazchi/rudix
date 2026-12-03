# v1.4.0 — Document Relationship Graph: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Implemented (pending merge; live Neo4j pass open, see V1_4_0_ROLLOUT.md)
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [../21_ENTERPRISE_GRAPH_EXTRACTION.md](../21_ENTERPRISE_GRAPH_EXTRACTION.md),
  [../03_RAG_WORKFLOW.md](../03_RAG_WORKFLOW.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md)

## 1. Purpose

Store how documents relate to each other in Neo4j, keep only the data the graph needs, and
answer "what is related to this document, and why" fast. Relations come first from data the
system already holds (no model cost), then from the documents' text.

## 2. What exists and what is missing

| Area | Today | Gap |
|---|---|---|
| Document node | Bare `MERGE` in `start_extraction_run` (org, id, `created_at`); `upsert_document_node` has no ingestion caller | No title, type, version, collection, or dates on the node |
| Chunk to Document | Property `source_document_id` only | No edge; traversals cannot start from a document |
| Document to Document | None | The feature this release adds |
| Null properties | `workspace_id`, `source_connector`, `document_version_id` never filled (`graph_rows.py`) | |
| Write order | Aliases written before evidence; `OPTIONAL MATCH (c:Chunk)` can miss on a first run | `MENTIONS` edges may be dropped (verify, then fix) |
| Lookup | `toLower(...) CONTAINS` label scan | No full-text index |
| Read path | Sequential on the caller's session; no cache | |
| Permissions | Traversal filtered by organization; only evidence filtered by document | Entity names from unreadable documents can surface |
| Uniqueness | Community edition: node keys become composite indexes | Enforced by `MERGE` only |

## 3. Data model

Nodes keep identifiers and the few properties used for filtering and display. Text stays in
Postgres and Qdrant.

### 3.1 Nodes

| Label | Key | Properties |
|---|---|---|
| `Document` | `(organization_id, document_id)` | `title`, `file_type`, `language`, `status`, `trust_status`, `current_version_id`, `effective_date`, `expiry_date`, `source_connector`, `updated_at`, `relation_count` |
| `Chunk` | `(organization_id, chunk_id)` | `source_document_id`, `page_number`, `chunk_index` |
| `Entity` | `(organization_id, entity_id)` | Existing |
| `Collection` | `(organization_id, collection_id)` | `name` |
| `Folder` | `(organization_id, folder_id)` | `name`, `source_connector`, `external_id` |
| `Topic` | `(organization_id, topic_id)` | `field_key`, `value` (from taxonomy, F256) |

### 3.2 Relationships

Every relationship carries `organization_id`, `source` (`metadata`, `text`, `similarity`,
`usage`, `llm`), `confidence` (1.0 for metadata), `created_at`, `updated_at`, and
`relation_id` (UUID5 of organization, type, endpoints).

| Type | From → To | Source of truth | Cost |
|---|---|---|---|
| `HAS_CHUNK` | Document → Chunk | `document_chunks` | None |
| `VERSION_OF` | Document → Document | `document_versions`, `current_version_id` | None |
| `SUPERSEDES` | Document → Document | `superseded_by_document_id` | None |
| `DUPLICATE_OF` | Document → Document | `duplicate_of_document_id`, `checksum` | None |
| `NEAR_DUPLICATE_OF` | Document → Document | Shared `chunk_hash` ratio above a threshold; property `overlap` | None |
| `IN_COLLECTION` | Document → Collection | `collection_documents` | None |
| `IN_FOLDER`, `CHILD_OF` | Document → Folder, Folder → Folder | `external_items.provider_parent_id` | None |
| `HAS_TOPIC` | Document → Topic | `document_metadata` | None |
| `REFERENCES` | Document → Document | Links, titles, and identifiers found in text (R14-05); properties `anchor`, `page_number`, `chunk_id` | CPU only |
| `SIMILAR_TO` | Document → Document | Top-k neighbours of a document vector in Qdrant (R14-06); property `score` | Vector search |
| `SHARES_ENTITY` | Document → Document | Derived from `EVIDENCE_FOR`; properties `entity_count`, `top_entity_ids`; kept only above a minimum | Cypher |
| `CO_CITED_WITH` | Document → Document | `citations` in the same answer; property `count` | None |

Symmetric relations (`SIMILAR_TO`, `SHARES_ENTITY`, `CO_CITED_WITH`, `NEAR_DUPLICATE_OF`) are
stored once with the smaller `document_id` first and queried without direction.

### 3.3 Indexes

- Range indexes: `Document(organization_id, document_id)`, `Chunk(organization_id,
  chunk_id)`, `Chunk(organization_id, source_document_id)`, `relation_id` per new type.
- Full-text index `entity_name_ft` on `Entity(canonical_name, normalized_name)` and
  `EntityAlias(normalized_name)`; full-text index `document_title_ft` on `Document(title)`.
  Queries always add the `organization_id` predicate after the index lookup.
- No vector index in Neo4j: vectors stay in Qdrant.

## 4. Work packages

Merge order: R14-01 → R14-02 → R14-03 → R14-04 → (R14-05, R14-06 in parallel) → R14-07 →
R14-08 → R14-09 → R14-10 → R14-11.

### R14-01 — Schema migration 0005 and write-path fixes

- `backend/app/domains/graph/schema.py`: migration `0005` adds the labels, relationship
  types, and indexes in section 3 (`IF NOT EXISTS`, Community-compatible).
- Fix the alias-before-evidence order in `write_entity_rows` (verify with a test that a first
  run produces `MENTIONS` edges), and fill `workspace_id`, `source_connector`,
  `document_version_id` in `graph_rows.py`.
- Uniqueness on Community (D9): all writes use `MERGE` on the key; a consistency check
  (`backend/scripts/check_graph_consistency.py`) reports duplicate keys and orphans, and runs
  in the graph health endpoint.
- Tests: migration is repeatable; consistency check on a seeded graph.

Implementation notes (R14-01, done):

- Document relationship types live in `DOCUMENT_RELATIONSHIP_TYPES`, not in
  `RELATIONSHIP_TYPES`: the latter is the entity-to-entity vocabulary the admin relation API
  validates and GraphRAG traverses, and widening it would let admins create `HAS_CHUNK`
  between entities. `Collection`, `Folder`, `Topic` were added to `NODE_LABELS`; `NODE_KEYS`
  maps each keyed label to its key property.
- `Document(organization_id, document_id)` and `Chunk(organization_id, chunk_id)` are not
  repeated in `0005`: `0001` already provides them (node key, or the composite index the
  runner creates on Community). New labels get plain composite indexes, so `0005` needs no
  fallback.
- `workspace_id` is the organization id (a Rudix workspace is an organization; documents
  have no separate workspace column). `source_connector` is the connector provider key for
  connector documents (read org-scoped, best effort) and unset for uploads. Alias ids do not
  include it, so ids written before 1.4.0 are unchanged.
- `document_version_id` is filled on `EVIDENCE_FOR` (evidence) rows only, not on relation
  or alias rows: a relation or alias is shared by every document that supports it, so a
  single version id on it would be wrong. The version is reached through the relation's
  evidence. `workspace_id` and `source_connector` are filled on all three row types.
- The organization-scoped cross-organization count is anchored on keyed labels; it misses
  edges between unkeyed nodes and relationships stamped with the caller's organization whose
  endpoints both belong to another one (the whole-deployment script form catches both).
  The consistency check runs 12 sequential queries, so its worst case is 12 times
  `NEO4J_QUERY_TIMEOUT_SECONDS` (documented in docs/07 and docs/21).
- Not yet verified against a live Neo4j 5 Community server: the `0005` Cypher (multi-label
  FULLTEXT index, relationship-property indexes, `SUPERSEDES` reuse) and the consistency
  queries (`EXISTS` subqueries, `CALL { UNION }`) were tested with in-memory fakes only.
  Before release, run once against `make up-graph` (Neo4j 5 Community): `cd backend &&
  make migrate-graph` twice (repeatable), then `scripts/check_graph_consistency.py`
  (follow-up, to record in the R14-11 rollout notes).
- The consistency check also counts `cross_organization_edges`. In the health endpoint it is
  opt-in (`include_consistency=true`, default off, keeping the current response cost) and
  always scoped to the caller's organization.
- Data safety: `0005` only adds indexes; undo by dropping them by name and deleting the
  `__GraphMigration {version: "0005"}` node. No Postgres change, so no Alembic migration.
  Documents extracted before the order fix keep their missing `MENTIONS` edges until they
  are re-extracted (graph reindex, or the R14-10 backfill).

### R14-02 — Relation model and service

- `backend/app/domains/graph/schemas/document_relations.py`: `DocumentRelation`
  (`relation_id`, type, endpoints, source, confidence, properties) and the type enum.
- `backend/app/domains/graph/repositories/document_relation_repository.py`: batched `UNWIND`
  upserts and deletes per type, through `run_write_batches`.
- `backend/app/domains/graph/services/graph_relation_service.py`: `sync_document(org, id)`
  computes the desired relations from Postgres, diffs against the graph, applies the delta.
  Idempotent: a retry produces no duplicates and no extra writes.
- Tests: upsert, diff, delete, retry idempotency, organization isolation.

Implementation notes (R14-02, done):

- `DocumentRelation` names its endpoints by key only (`from_id`, `to_id`); the labels follow
  from the type (`RELATION_ENDPOINTS`), so Cypher interpolates labels and types only from the
  fixed vocabulary. `DocumentRelationType` mirrors `DOCUMENT_RELATIONSHIP_TYPES` (a test
  keeps them equal). `RelationSource` holds the five sources of section 3.2. Properties are
  bounded (16 keys, scalar or list of scalars, strings up to 512 characters, lists up to 32)
  and cannot overwrite the base fields.
- `sync_document(session, organization_id, document_id)` takes the Postgres session as its
  first argument. Desired relations come from builders (`RelationBuilder` protocol: `name`,
  `relation_types`, `build(session, document)`); R14-03 supplies them. Each builder owns its
  types and only owned types are diffed, so R14-05 and R14-06 can add their own builders
  without metadata syncs deleting their edges.
- Failure handling: a failed graph read writes nothing (`failed`); a failed builder keeps its
  types out of the diff (`partial`); a failed write batch is `partial` and the next sync
  writes only what is still missing. A document missing from the organization yields no
  desired relations, so a sync removes its remaining relations (the R14-04 delete path can
  reuse this).
- `CHILD_OF` (Folder → Folder) does not touch a document, so the per-document read cannot
  see it; desired relations that do not touch the document are read by `relation_id` and are
  never deleted by a document sync. Stale `CHILD_OF` edges are left to the folder builder or
  the backfill repair (R14-03, R14-10).
- Not in this package: the per-document graph version bump (R14-07 adds it with the cache)
  and `Document.relation_count` (section 3.1), which belongs with the builders and reads.
- No Postgres change, so no Alembic migration; no new setting.
- Review follow-ups. Property lists must hold one item type (Neo4j rejects mixed lists, and
  one bad row would fail its whole batch). `created`, `updated` and `deleted` count only
  rows of committed batches; the service sends one batch per repository call to know this.
  Cypher has been checked against the in-memory fake only: MERGE on `relation_id`,
  `SET r += row.properties` with nulls and the anchored undirected read still need a run
  against a live Neo4j 5 Community server (with R14-03's integration tests or the R14-11
  rollout check). R14-03/R14-04 must serialise relation syncs per organization or document
  pair (for example a Celery lock), because Community has no uniqueness constraints and two
  concurrent MERGEs can duplicate an edge or a `Document` node; the R14-01 consistency check
  should report and repair duplicate `relation_id` edges. R14-03 builders must resolve the
  other endpoint through organization-scoped repositories, since the service checks only
  `row.organization_id`, not whether an endpoint id belongs to another organization.

### R14-03 — Metadata relations (no model calls)

- Builders in `backend/app/domains/graph/services/relation_builders/`: `versions.py`,
  `duplicates.py`, `collections.py`, `folders.py`, `topics.py`, `near_duplicates.py`,
  `co_citations.py`. Each reads Postgres through existing repositories and returns
  `DocumentRelation` rows.
- Stage `graph_relations` in the ingestion chain after `finalize`
  (`backend/app/workers/ingestion/stages/graph_relations.py`), on the `documents.graph`
  queue; independent of entity extraction, so it runs when `ENTERPRISE_GRAPH_ENABLED` is on
  even if LLM extraction is off. A failure never fails the document
  (`graph_relations_status` on the document).
- Event-driven updates for changes outside ingestion: collection membership, taxonomy values,
  version promotion, trust status, connector move or rename, new citations (batched, at most
  one sync per document per interval). Uses the existing outbox pattern so retries are safe.
- Tests: one per builder; idempotent re-sync; event debounce.

Implementation notes (R14-03, done):

- Builders: `versions`, `duplicates`, `collections`, `folders`, `topics`, `near_duplicates`,
  `co_citations`, wired by `metadata_relation_service()`. `HAS_CHUNK` has no builder in this
  package (the plan's builder list omits it); node properties (`Document.title`,
  `Collection.name`, `Topic.value`, section 3.1) are not written yet, so `HAS_TOPIC` carries
  `field_key` and `value` on the relation. Both are left to R14-07/R14-08, which read them.
- Deviation, `VERSION_OF`: `document_versions` rows belong to one document, so no
  document-to-document lineage exists in Postgres. The builder links a document to the
  previous upload with the same file name (case-insensitive) and different content, with
  confidence 0.7; `SUPERSEDES` is explicit (`superseded_by_document_id`).
- Deviation, `NEAR_DUPLICATE_OF` overlap is shared distinct text hashes over the larger
  document's distinct hashes (not a union), restricted to `DOCUMENT_INDEX_VERSION`.
- Stage `graph_relations` is the last stage of `CHAIN_ORDER` (after `graph_extract`), a
  `POST_FINALIZE` stage like it: skipped for evaluation re-ingest, never fails the document.
  Outcome in `documents.graph_relations_status` (nullable column, migration
  `20261204_0001`, no CHECK so the large `documents` table is not scanned); with the graph
  disabled it records `skipped`. The sync holds its Postgres session while it writes to
  Neo4j (the service takes a session), unlike `graph_extract`.
- Events: `application/graph/relation_events.py`. Delay and debounce use
  `outbox.enqueue(available_at=...)` (a new optional argument): the row is left to the relay
  and its dedupe key is document plus window, so a burst collapses into one trailing sync.
  Hooks sit in the collection and metadata repositories, dynamic collection refresh,
  `update_document_trust_status`, `create_document_version`, `create_citations_bulk` (two or
  more cited documents) and the connector differ (move, rename). They do nothing while the
  graph is off. Per-pair serialisation of syncs (R14-02 note) is not built: a second sync of
  one document can only run after the debounce window or another ingestion; Celery
  concurrency on the graph queue still allows overlap, so the R14-01 consistency repair
  remains the safety net.
- Not run against a live Neo4j; tests use the in-memory fake and Postgres-free SQLite.

### R14-04 — Lifecycle: delete, version, permissions

- Document delete removes the node, its `HAS_CHUNK` edges, and every document relation;
  version change re-syncs `VERSION_OF` and re-derives text and similarity relations.
- `clear_document_graph_facts` keeps document relations when only entity facts are cleared.
- Entity extraction (existing) uses the organization's provider (R11-07) and the `utility`
  profile option (R12-02); extraction cost is recorded per document through
  `trace_llm_call`, which is missing today.
- Tests: delete leaves no orphans; re-ingest does not duplicate; cross-organization isolation.

Implementation notes (R14-04, done):

- Delete: `repositories/document_graph_deletion.py` runs one write transaction bound to the
  organization: delete the document relations touching the `Document` node (both
  directions, every `DOCUMENT_RELATIONSHIP_TYPES` type) and collect the related documents
  and the `Collection`/`Folder`/`Topic` endpoints; `DETACH DELETE` the document's `Chunk`
  nodes (by `source_document_id`), its `ExtractionRun` nodes and the node; then prune the
  endpoints nothing points to, plus the parent folders emptied that way (one pass per level,
  at most 16). `clear_document_graph_facts(delete_document_node=True)` calls it before the
  orphan sweeps (a `HAS_CHUNK` edge would otherwise keep chunks alive) and returns the extra
  counts and `related_document_ids`. The deletion worker (`workers/ingestion/deletion_graph.py`)
  queues a debounced relation sync (reason `document_deleted`) for those documents after the
  `deleted` commit, so a `VERSION_OF` chain closes over the gap. Graph failures never block
  the delete and are logged with the exception class only (the `delete_graph` event now has
  `error_type`, not `error`).
- `GraphRelationService.sync_document` treats a `delete_requested`, `deleting` or `deleted`
  document as missing (no desired relations), so a late or debounced sync removes what is
  left and never recreates the node; `INACTIVE_DOCUMENT_STATUSES` moved to the service and
  the builders reuse it.
- `delete_relations_for_document` (entity facts) now matches `(a)-[r]->()` with `a` neither a
  `Document` nor a `Folder`: document relations always start at one of those, while entity
  relations run `Entity`-to-`Entity` (`SUPERSEDES` is in both vocabularies, so a type filter
  would not do).
- Version change: no new code. `create_document_version` already queues a sync of all
  metadata builders (R14-03), which recomputes `VERSION_OF`. R14-05 and R14-06 must add their
  builders to the service `run_relation_sync` uses (`metadata_relation_service()` today) so
  a version change re-derives `REFERENCES` and `SIMILAR_TO` too.
- Extraction: `domains/graph/services/extraction_routing.py`. The worker resolves an
  `ExtractionRoute` per document: `get_chat_provider_for(ProviderContext(org, task_type))`
  (organization key when set, else platform key) and, with the new
  `GRAPH_EXTRACTION_MODEL_PROFILE=utility` (default `default` = unchanged model), the
  organization's `utility` profile via `resolve_utility_profile_cached`. The services take an
  optional `route` (without one they keep `get_chat_provider()`) and total tokens and
  catalogue cost per completed call (`ExtractionUsage`). Per-document cost: every call is
  still traced once by the provider layer; `llm_task` gained `document_id` (inherited by
  nested tasks) and the trace carries it to Langfuse metadata; the worker writes one usage
  event `document.graph_extraction` per extraction run inside a usage ledger (so
  `credential_source` is filled), also when strict mode fails the run after calls were made.
- Safe errors: extraction logs no longer carry provider messages, pydantic validation text
  (which quotes model output) or entity names.
- No Postgres change, no Alembic migration. Not run against a live Neo4j: the deletion Cypher
  (`elementId`, `EXISTS { MATCH (n)<--() }`, aggregation after `DELETE`) was checked with the
  in-memory fake only; add it to the R14-11 `make up-graph` pass.
- Not built here: a `HAS_CHUNK` builder (no builder writes the edge yet; the delete removes it
  when one does); removing the graph of a document whose graph delete failed (the document
  is `deleted`, a second delete task is skipped) is left to the R14-10 repair.

### R14-05 — References from text

- `backend/app/domains/documents/extraction/reference_extractor.py`: hyperlinks from PDF and
  DOCX, explicit mentions of other documents by title or identifier ("see Policy X",
  document numbers), matched to documents in the same organization by exact title,
  normalized title, filename, connector URL, and identifier patterns from settings.
- Ambiguous matches are stored as candidates with lower confidence and are not traversed by
  default; an admin view lists them for review (uses the existing review pattern, F138).
- No model call by default; an optional `utility` pass resolves candidates when enabled.
- Tests: link and title matching, ambiguity handling, document text never logged.

Implementation notes (R14-05, done):

- Extractor: `domains/documents/extraction/reference_extractor.py` (pure: links of PDF and DOCX,
  mentions, normalizers). Matching: `domains/graph/services/reference_resolution.py`. Builder:
  `relation_builders/references.py`, added to `metadata_relation_builders()` so
  `run_relation_sync` (and with it a version change) re-derives `REFERENCES`.
- Persistence the plan did not name: table `document_references` (migration `20261204_0002`,
  strict RLS, `RLS_STRICT_TABLES_1_4_0`) holds every found reference with its status
  (`resolved`, `pending`, `approved`, `rejected`); it is what makes review decisions durable
  and lets a sync of the target document return the incoming edges (a sync deletes stored edges
  of its types that it does not return). `documents.reference_links` (JSON) holds the file's
  hyperlinks, written by the extract stage when the graph and `GRAPH_REFERENCES_ENABLED` are on.
- `run_relation_sync` now commits after `sync_document` (builders may store rows).
- Admin view: backend endpoints only (`GET /admin/graph/reference-candidates`, `POST
  .../{id}/decision`); no frontend page in this package.
- Optional utility pass: `reference_utility.py`; traced under task type `utility`;
  `resolve_extraction_route` gained `model_profile`. No per-document usage event for it yet.
- "Exact" edges: url, file name, exact title, identifier; a unique normalized-title match is an
  edge at 0.75 (property `match`), ambiguous ones are candidates at 0.4. R14-07 decides the
  default traversal threshold from `confidence` and `match`.
- Known gap (follow-up R14-10 backfill or periodic rescan): a source is matched only when it
  is synced, so documents uploaded later are not linked from earlier mentions, a new same-title
  document does not demote a resolved match, and a renamed target keeps its match. Also
  follow-ups: a frontend review page (reason: this package delivers the contract first) and
  rejecting `resolved` rows.
- Not covered: titles without a cue word; documents extracted before this release have no links.

### R14-06 — Similarity relations

- Document vector: mean of chunk vectors, stored as a point in a per-organization Qdrant
  collection `document_vectors` (payload: `organization_id`, `document_id`,
  `index_generation`).
- `SIMILAR_TO` for the top `GRAPH_SIMILAR_TOP_K` neighbours above
  `GRAPH_SIMILAR_MIN_SCORE`, refreshed for the document and its previous neighbours on
  change; a periodic task repairs drift.
- `SHARES_ENTITY` recomputed for the document from its entity evidence, with a cap per
  document.
- Tests: neighbour selection, cap, refresh on change, organization filter on every search.

Implementation notes (R14-06, done):

- Code: `repositories/document_vector_repository.py` (Qdrant adapter),
  `repositories/document_entity_overlap_repository.py` (Cypher), builders `similar.py` and
  `shares_entity.py` in `relation_builders/`, both added to `metadata_relation_builders()`
  (so `run_relation_sync` and a version change run them). Details and settings: docs/21.
- Deviation, collection: one collection `document_vectors` for all organizations (not one per
  organization); isolation is the `organization_id` payload filter (tenant-indexed) on every
  search and delete, like the chunk collection. It is created lazily by the builder (not by
  the startup bootstrap) and is named `document_vectors_<size>` when the vector size differs
  from `QDRANT_VECTOR_SIZE`. `index_generation` is the active chunk generation (0 in legacy
  mode).
- Edge rule: top k, plus candidates within k x factor that list the document in their own
  top k (keeps the symmetric set stable; see docs/21). Neighbours of a changed vector are
  re-synced through the existing debounced outbox, with no cascade.
- `SHARES_ENTITY` reads `EVIDENCE_FOR` through Cypher; the first sync of a document whose
  entities are extracted later is corrected by the next sync (re-extraction does not queue
  one yet; the R14-10 backfill and the repair of failed syncs cover it).
- Repair: beat task `documents.graph_relations_repair` re-queues documents with a `failed` or
  `partial` relation status. It does not detect silent drift (for example vectors changed by a
  reindex that did not re-run the stage); R14-10 owns the full re-derivation.
- Not run against a live Qdrant or Neo4j: tests use an in-memory Qdrant fake with filter and
  cosine semantics and the Neo4j fake. Check on `make up-graph`: collection creation,
  `query_points` by point id with a payload filter, `query_batch_points`, and the
  `SHARES_ENTITY` Cypher (add to the R14-11 rollout pass).
- No Postgres change, no new dependency.

### R14-07 — Fast, permission-safe reads

- `backend/app/domains/graph/repositories/document_relation_queries.py`:
  - `related_documents(org, document_id, types, allowed_document_ids, limit)`: one hop,
    index-backed, ordered by a weighted score (type weight × confidence × recency).
  - `relation_path(org, a, b, max_hops)`: shortest path, at most 3 hops, relation allowlist.
  - `neighbourhood(org, document_ids, depth, limit)`: bounded expansion for retrieval.
- Permission filter inside the traversal: every `Document` reached must be in
  `$allowed_document_ids` (or the organization-wide allowed set), and entity names are
  returned only when at least one supporting chunk belongs to an allowed document. This
  closes the gap in `graphrag_repository.py`.
- Seed lookup uses the full-text indexes instead of `CONTAINS`.
- All queries parameterized, with `LIMIT`, the 10 s timeout, and `PROFILE`-checked plans
  recorded in the docs.
- Cache: Redis, key `(org, document_id, types, permission fingerprint, graph version)`; a
  per-document graph version is bumped by `sync_document`. TTL from settings.
- The graph branch of retrieval runs concurrently with vector and keyword search on its own
  Neo4j session (the "0.5.0 performance item" noted in `parallel_retrieval_optimizer.py`).
- Tests: permission leak regression (an unreadable document and its entities never appear),
  cache invalidation on sync, hop and limit caps.

Implementation notes (R14-07, done):

- Code: `repositories/document_relation_queries.py` (the three reads, `GraphReadFailed`),
  `schemas/document_relation_reads.py` (read models, type weights, caps),
  `repositories/document_graph_versions.py` (per-document graph version in the state Redis),
  `services/document_relation_read_service.py` (cache). Details, weights and caps: docs/21.
- Reads traverse only document-to-document types; `allowed_document_ids=None` means the whole
  organization (the chat pipeline's existing meaning), `[]` reads nothing. Default traversal
  threshold (decided for R14-05): `GRAPH_RELATION_MIN_CONFIDENCE=0.5`, so `REFERENCES`
  candidates (0.4) are not followed and unique normalized-title (0.75) and utility (0.7)
  matches are. Recency is the relation's `updated_at` (the `Document` node has no dates yet).
- Graph version: `sync_document` bumps the document and the other end of every relation it
  wrote or deleted (the per-document read now also returns the other endpoint,
  `StoredRelation.other_document_id`); the deletion worker bumps the document and its former
  neighbours. Only `related_documents` is cached; path and neighbourhood are not.
- GraphRAG (`graphrag_repository.py`): `find_entities_by_name` and `find_related_entities`
  take `allowed_document_ids` (evidence-backed entities, aliases by `source_document_id`);
  `GraphRetrievalService` passes the caller's set and stops early on an empty one. Found and
  fixed on the way: the related-entities query had two `WHERE` clauses whenever the
  relation-type allowlist was set (always, from settings), so it failed and returned no
  related entities; the `detail=str(exc)` field (raw driver message) was dropped from those logs.
- Seed lookup: `GRAPH_ENTITY_LOOKUP_MODE=fulltext` (default) with a `CONTAINS` fallback in
  the same session when the index query fails; `contains` restores the scan. Deviation from
  "defaults to current behaviour": the plan asks for the full-text lookup, and the fallback
  keeps working without migration `0005`.
- Concurrency: `GRAPH_RETRIEVAL_CONCURRENT=true` (default) runs the graph branch as a task on
  its own session from the optimizer's session factory; a cancelled retrieval cancels it.
- New settings: `GRAPH_RELATION_MIN_CONFIDENCE`, `GRAPH_RELATION_QUERY_MAX_LIMIT`,
  `GRAPH_RELATION_RECENCY_DAYS`, `GRAPH_RELATION_CACHE_TTL_SECONDS`, `GRAPH_ENTITY_LOOKUP_MODE`,
  `GRAPH_RETRIEVAL_CONCURRENT`. No Postgres change, no Alembic migration, no new dependency.
- Not done: `PROFILE`-checked plans and latency figures. No live Neo4j was available (no
  Docker in this package), so docs/21 records the expected plan shape as unverified; capture
  the real plans in the R14-11 `make up-graph` pass, together with the Cypher of R14-01 to
  R14-06. The tests evaluate the reads with an in-memory fake that mirrors the predicates.
- Known limits: the full-text index spans all organizations and reads at most 1,000 hits
  before the organization predicate (recall, not safety); `neighbourhood` at depth 2
  enumerates paths before aggregating (bounded by the per-builder caps); the GraphRAG
  multi-hop traversal checks readability on the returned entity only, not on entities in
  between (no name leaks, but hop counts can reflect hidden evidence; docs/21 section 9).
- Follow-ups from review: R14-08/R14-09 resolve the caller's readable document set in the
  explorer routes and pass it to `search_entities`, `get_entity_neighbors` and the evidence
  read, with leak-regression tests like `test_graphrag_entity_leaks_r14_07.py`. The R14-11
  `make up-graph` pass runs every R14-07 query (full-text `queryNodes ... YIELD ... WHERE`,
  `$weights[type(r)]`, `duration.inDays`, `shortestPath` with `all()` predicates, the depth-2
  neighbourhood, the corrected related-entities `WHERE ... AND`), records the `PROFILE` plans
  and p95 latencies in docs/21, and runs the Postgres-only tests
  (`test_parallel_retrieval_sessions_pg.py`) to check the concurrent graph branch's own
  session against RLS and tenant binding.

### R14-08 — API

Router `backend/app/interfaces/http/document_relations.py`, permission `graph_view` plus
document access (PolicyEngine):

| Method | Path | Returns |
|---|---|---|
| `GET` | `/documents/{id}/relations` | Related documents grouped by type, with reason and evidence (anchor, shared entities, score); paginated, server-side limit cap |
| `GET` | `/documents/{id}/relations/graph` | Nodes and edges for a small neighbourhood (depth 1 or 2), capped |
| `GET` | `/documents/relations/path` | Path between two documents |
| `POST` | `/admin/graph/relations/backfill` | Starts the backfill (owner or admin), returns a job ID |
| `GET` | `/admin/graph/relations/status` | Counts per type, last sync, failures |

Responses use Pydantic schemas, compact fields, and never include chunk text beyond a
truncated snippet.

Implementation notes (R14-08, done):

- Routers: `interfaces/http/document_relations.py` (the three reads) and
  `interfaces/http/admin_graph_relation_ops.py` (status, backfill; included before
  `admin_graph_relations` so `/relations/status` is not read as a `{relation_id}`). Orchestration:
  `application/graph/document_relation_api.py`; contracts: `schemas/document_relation_api.py`
  and `schemas/relation_admin.py`. Endpoint details: docs/07 and docs/21.
- Permission: `graph:view` (`require_permission`) plus `require_document_policy_access(view)` on
  the anchor (404 when unreadable). The traversal gets the caller's readable set
  (`readable_document_ids` in `permission_fingerprint.py`, `None` for owners and admins), so the
  R14-07 follow-up (resolve the readable set in the route layer) is done for the document
  relation reads. The explorer entity routes (`search_entities`, neighbours, evidence) still do
  not pass a readable set; that follow-up remains open for R14-09.
- Deviation, backfill: the plan puts the backfill task in R14-10; the endpoint needs something
  to start, so a minimal resumable task `documents.graph_relations_backfill` was built here (batch
  of indexed documents by id cursor, debounced syncs through the outbox, next batch chained with a
  delay). R14-10 owns per-job progress (the status endpoint has no per-job state; `job_id` only
  correlates audit and logs), metrics, and the evaluation. No concurrent-job guard: two starts
  queue two jobs, harmless because syncs are deduplicated per window and idempotent.
- Pagination reaches at most `GRAPH_RELATION_QUERY_MAX_LIMIT` rows (offset plus limit).
- "Last sync" in the status is the latest relation `updated_at` in the graph (no per-document
  sync timestamp exists); failures are documents with `graph_relations_status` failed or partial.
- No Postgres migration. Cypher of the count query is untested against a live Neo4j (add to the
  R14-11 `make up-graph` pass).

### R14-09 — Use in retrieval, agents, and the UI

- Retrieval: after rerank, expand with chunks from documents related to the top results
  (`REFERENCES`, `SUPERSEDES`, `VERSION_OF` first), within the context budget; a superseded
  document is downranked and its successor is surfaced. Behind `FEATURE_ENABLE_GRAPH_RAG`
  and a new `graph_document_expansion` profile field, default off until R14-10.
- Trust panel: "Related sources" with the relation reason.
- Agent tools (needs `1.3.0`): `get_related_documents` and `explain_relation`, read-only,
  MCP-exposed with compact, paginated results.
- Frontend: "Related documents" tab on the document page (list grouped by reason, and a small
  graph view), using the existing graph explorer components; loading, empty, error,
  forbidden states; i18n.

Implementation notes (R14-09, done):

- Retrieval: `apply_related_document_expansion` runs in `RerankPackStage` after the not-found
  decision (so not-found and confidence are unchanged) and before parent expansion, in its own
  stage budget `related_expansion` (`CHAT_STAGE_BUDGET_RELATED_EXPANSION_MS`, optional, skips
  on timeout). Profile fields `graph_document_expansion` (false),
  `graph_document_expansion_max_chunks` (4), `graph_document_expansion_max_tokens` (1500);
  settings `GRAPH_DOCUMENT_EXPANSION_SEED_DOCUMENTS` (3), `..._RELATIONS_PER_SEED` (5),
  `..._CHUNKS_PER_DOCUMENT` (2). "Downranked" means the superseded document's chunks move to
  the end of the context, and only when its successor is readable and made it in; nothing is
  removed. Keyword-sourced chunks carry `similarity_score=0.0` and retrieval source
  `graph_relation`. Added chunks get their own injection scan with action "drop", whatever the
  profile's injection action.
- Trust metadata: `related_sources` (additive); the chat golden fixtures gained
  `"related_sources": null`.
- Agent tools: capability `documents.read`, surfaces `api` and `mcp`, gated by the existing
  `graph_rag` feature flag and `ENTERPRISE_GRAPH_ENABLED` (no new flag); the org-resolved
  `graph_rag` flag only affects agent-loop selection, MCP and direct API executions check
  `ENTERPRISE_GRAPH_ENABLED` like the R14-08 REST routes. Both tools apply the same
  hidden-status and view checks to every given document. New safe error
  `tool_unavailable` (`ToolUnavailableError`) for a disabled or unreadable graph. The
  `tool_loop` prefix snapshot changed once.
- Deviation, frontend: the plan says "using the existing graph explorer components"; those
  render entities and their evidence, not documents, so the tab has its own list and a small
  SVG graph (`RelationGraphView.tsx`) with a text list of the same edges for screen readers.
- Deviation, context budget: the plan says "within the context budget"; the expansion runs
  after context packing with its own cap (`graph_document_expansion_max_tokens`), so the final
  context can exceed the packer's budget by up to that many tokens.
- Deviation, scope: question filters narrowed by the R12-10 classifier are not applied to the
  expansion; it uses the run's scope (never wider than the caller may read).
- Follow-ups: the R14-08 open item (readable set for the explorer entity routes) is still open;
  the R14-10 evaluation decides the expansion default; the R14-11 live Neo4j pass covers the
  reads the expansion and tools use.

### R14-10 — Backfill, evaluation, observability

- Backfill task: iterates documents per organization in batches, resumable by cursor,
  rate-limited, idempotent; progress in the admin status endpoint.
- Evaluation: multi-document questions added to the accuracy set (needs R12-11); a retrieval
  metric "related document recall"; the expansion default changes only if accuracy holds.
- Metrics: `rudix_graph_relation_sync_seconds`, `rudix_graph_relations_total{type}`,
  `rudix_graph_query_seconds{query}`, cache hit rate; alert on p95 query latency (existing
  F291 threshold) and on sync failures.

Implementation notes (R14-10, done):

- Backfill: the R14-08 task is unchanged (batches by id cursor, rate limit by the outbox delay,
  idempotent); R14-10 adds per-job progress in Redis (`relation_backfill_progress.py`, best
  effort, latest job only, `GRAPH_BACKFILL_PROGRESS_TTL_SECONDS`) and the additive `backfill`
  object of the status endpoint. No Postgres table was added for jobs (no migration); progress
  is lost after the TTL or a Redis flush, and the `documents` counts stay the durable view. No
  concurrent-job guard (see R14-08).
- Metrics: `rudix_graph_relation_sync_seconds{outcome}`, `rudix_graph_relation_syncs_total
  {outcome}`, `rudix_graph_relations_total{type,change}`, `rudix_graph_relations_deleted_total
  {type}`, `rudix_graph_query_seconds{query,outcome}`. Cache hit rate reuses the existing
  `rudix_cache_hits_total` and `rudix_cache_misses_total` (`namespace="graph_related_documents"`).
  Alerts in `rules/graph.yml`; the latency alert hard-codes the F291 default (2 s) in the rule.
  `promtool test rules` has no unit test for these rules (CI-only tool, not available here).
- Evaluation: two multi-document questions (`expected_documents`) in the smoke set, the
  `related_document_recall` metric and a smoke floor of 0.5 (it measures 1.0: plain retrieval
  already reaches both documents of this small corpus). Deviation: the plan asks for the metric
  in "the accuracy set (needs R12-11)"; it is added to the deterministic smoke and the pure
  metric is reusable by the nightly runner, but the nightly evaluation dataset, the worker
  scoring (`workers/evaluation`) and the quality-gate threshold field are not wired, because the
  smoke has no graph and a gate on an unmeasured value would be invented. Open follow-up: add
  `expected_documents` to evaluation dataset cases and a `related_document_recall_min` gate
  field when a live paired run exists.
- Expansion default: `graph_document_expansion` stays off (decision recorded in docs/12). The
  rule "changes only if accuracy holds" cannot be met without a live model and a populated
  graph.

### R14-11 — Documentation

- Update `docs/21_ENTERPRISE_GRAPH_EXTRACTION.md` (model, sync, queries with plans),
  `docs/03_RAG_WORKFLOW.md`, `docs/07_API_DESIGN.md`,
  `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md` (traversal permission rule),
  `docs/12_EVALUATION_AND_MONITORING.md`, `.env.example`, `docs/CHANGELOG.md`.

Implementation notes (R14-11, done):

- Each package updated its own sections of docs/03, 07, 11, 12, 21, `.env.example` and the
  changelog; R14-11 checked that every 1.4.0 setting is in `.env.example` and documented in docs/03 or docs/21, and
  added the rollout record `V1_4_0_ROLLOUT.md` with its index entry.
- Not done: the live `make up-graph` pass (Cypher of `0005` and the consistency queries,
  `PROFILE` plans, latency against the exit targets, concurrent sync duplicates). Docker was
  not available; the open items and the follow-ups of R14-01 to R14-10 are listed in the
  rollout record.

## 5. Exit criteria

- After upload, a document's metadata relations exist without any model call.
- `GET /documents/{id}/relations` answers from an index-backed, one-hop query; target p95
  under 150 ms warm and under 500 ms cold on the load fixture (targets until measured).
- No document, relation, or entity name from an unreadable document appears in any response
  (regression test).
- Delete and re-ingest leave no orphans or duplicates (consistency check passes).
- Backfill completes and is resumable.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Dense relations slow traversals (hub documents) | Caps per type per document, `relation_count`, one-hop default, limits in every query |
| Similarity edges go stale | Refresh on change for the document and its neighbours; periodic repair |
| Wrong `REFERENCES` matches | Confidence and candidate status; only exact matches traversed by default |
| Community edition lacks enforced node keys | `MERGE` on keys, consistency check, tests |
| Graph and Postgres drift | `sync_document` is a diff against Postgres; backfill doubles as repair |
