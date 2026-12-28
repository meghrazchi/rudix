# 21 - Enterprise Graph Extraction

Enterprise Graph Extraction enriches indexed documents with a Neo4j knowledge graph of canonical entities, relationships, and evidence links. The graph layer is entirely optional - all upload, RAG, and chat flows continue to work normally when it is disabled. Relations between files do not need Neo4j: see [File relations without Neo4j](#file-relations-without-neo4j).

---

## Table of Contents

1. [Architecture overview](#1-architecture-overview)
2. [Configuration reference](#2-configuration-reference)
3. [Extraction pipeline](#3-extraction-pipeline)
4. [Entity types](#4-entity-types)
5. [Relationship types](#5-relationship-types)
6. [Entity resolution](#6-entity-resolution)
7. [Graph extraction lifecycle](#7-graph-extraction-lifecycle)
8. [Neo4j schema](#8-neo4j-schema)
9. [GraphRAG retrieval](#9-graphrag-retrieval)
10. [API reference](#10-api-reference)
11. [Deployment](#11-deployment)
12. [Troubleshooting](#12-troubleshooting)

---

## 1. Architecture overview

```
Upload / Connector sync
        │
        ▼
  Document pipeline (Celery worker)
        │
        ├── text extraction → chunking → embeddings → Qdrant
        │
        └── graph extraction (when enabled)
                │
                ├── Stage 1: Entity extraction (LLM → Neo4j Entity nodes)
                ├── Stage 2: Entity resolution (dedup / merge)
                ├── Stage 3: Relation extraction (LLM → Neo4j typed edges)
                └── Evidence linking (Chunk → Entity provenance)
```

**Storage responsibilities**

| Store      | Holds |
|------------|-------|
| PostgreSQL | Source-of-truth for documents, chunks, users, workspaces |
| Qdrant     | Dense embeddings for semantic similarity search |
| Neo4j      | Derived canonical entities, aliases, typed relationships, evidence links |

Neo4j is derived data only. Dropping the graph database and re-indexing all documents rebuilds it completely.

---

## 2. Configuration reference

All variables are set in `.env`. Restart the API and Celery workers after changes.

### 2.1 Neo4j connection

| Variable | Default | Description |
|----------|---------|-------------|
| `ENTERPRISE_GRAPH_ENABLED` | `false` | Master switch. Set `true` to activate the graph layer. |
| `DOCUMENT_RELATIONS_ENABLED` | `true` | Relations between files in PostgreSQL. Does not need Neo4j. |
| `CHAT_RELATION_CONTEXT_ENABLED` | `true` | Chat uses these relations (current version, attachments, no copies). |
| `GRAPH_RELATIONS_CATCH_UP_BATCH_SIZE` | `500` | Documents without relations filled in per run of the repair task. |
| `NEO4J_URI` | `bolt://localhost:7687` | Bolt URI. Supported schemes: `bolt://`, `neo4j://`, `bolt+s://`, `neo4j+s://`. |
| `NEO4J_USERNAME` | `neo4j` | Neo4j username. |
| `NEO4J_PASSWORD` | *(required)* | Neo4j password. Never logged. Rotate before production. |
| `NEO4J_DATABASE` | `neo4j` | Target database name. |
| `NEO4J_CONNECTION_TIMEOUT_SECONDS` | `5` | TCP connect timeout. |
| `NEO4J_QUERY_TIMEOUT_SECONDS` | `10` | Per-query execution timeout. |
| `NEO4J_MAX_CONNECTION_POOL_SIZE` | `50` | Bolt connection pool per process. |

### 2.2 Entity extraction

| Variable | Default | Description |
|----------|---------|-------------|
| `FEATURE_ENABLE_ENTITY_EXTRACTION` | `false` | Enable LLM-based entity extraction after chunking. Requires `ENTERPRISE_GRAPH_ENABLED=true`. |
| `ENTITY_EXTRACTION_BATCH_SIZE` | `10` | Chunks sent to the LLM per batch (1–50). |
| `ENTITY_EXTRACTION_TIMEOUT_SECONDS` | `60` | Per-batch LLM call timeout (5–300 s). |
| `ENTITY_EXTRACTION_MAX_RETRIES` | `2` | Retry count on LLM timeout or error (0–5). |
| `ENTITY_EXTRACTION_STRICT_MODE` | `false` | When `true`, extraction failure aborts the document pipeline. Default: count errors and continue. |
| `GRAPH_EXTRACTION_MODEL_PROFILE` | `default` | Model of entity and relation extraction (1.4.0, R14-04). `default`: the deployment's default chat provider and model, as before. `utility`: the organization's `utility` profile (R12-02; it falls back to the organization's chat profile until a helper model is configured). |

**Provider and cost (1.4.0, R14-04).** Extraction calls are bound to the document's
organization (`ProviderContext`, R11-07): the organization's own key is used when it has
one, else the platform key (D2). Each call is traced once by the provider layer
(`trace_llm_call`, task `graph_extraction`) with the document id in the trace metadata, and
each extraction run writes one usage event `document.graph_extraction` (organization,
uploader, model, provider, input, output and cached tokens, catalogue cost, credential
source, `task_type`, and `metadata.document_id` and `metadata.llm_calls`; no text). No event
is written when no call completed. Extraction logs carry the error kind or exception class
only (no model output, no entity names, no provider message).

### 2.3 Entity resolution

| Variable | Default | Description |
|----------|---------|-------------|
| `FEATURE_ENABLE_ENTITY_RESOLUTION` | `false` | Enable cross-document deduplication of canonical entities. |
| `ENTITY_RESOLUTION_AUTO_MERGE_THRESHOLD` | `0.88` | Score ≥ this → auto-merge into existing canonical record. |
| `ENTITY_RESOLUTION_REVIEW_THRESHOLD` | `0.65` | Score in [review_threshold, auto_merge_threshold) → flag for manual review. |

### 2.4 Relation extraction

| Variable | Default | Description |
|----------|---------|-------------|
| `FEATURE_ENABLE_RELATION_EXTRACTION` | `false` | Enable LLM-based relationship extraction. Runs after entity extraction. |
| `RELATION_EXTRACTION_BATCH_SIZE` | `10` | Chunks per LLM batch (1–50). |
| `RELATION_EXTRACTION_TIMEOUT_SECONDS` | `60` | Per-batch LLM call timeout (5–300 s). |
| `RELATION_EXTRACTION_MAX_RETRIES` | `2` | Retry count on LLM error (0–5). |
| `RELATION_CONFIDENCE_THRESHOLD` | `0.5` | Relations below this score receive status `low_confidence`. |
| `RELATION_EXTRACTION_REVIEW_MODE` | `false` | When `true`, all relations start as `unverified` regardless of confidence. |
| `RELATION_EXTRACTION_STRICT_MODE` | `false` | When `true`, pipeline fails on extraction error. |

### 2.5 GraphRAG retrieval

| Variable | Default | Description |
|----------|---------|-------------|
| `GRAPH_RAG_MAX_HOPS` | `2` | Maximum traversal depth from seed entities (1–5). |
| `GRAPH_RAG_MAX_RELATED_ENTITIES` | `8` | Entity expansion limit per query (1–50). |
| `GRAPH_RAG_MAX_CHUNKS` | `5` | Graph-sourced chunks merged into retrieval context (1–50). |
| `GRAPH_RAG_CONFIDENCE_THRESHOLD` | `0.6` | Minimum evidence confidence for GraphRAG inclusion. |
| `GRAPH_RAG_RELATION_TYPE_ALLOWLIST` | All types | Comma-separated list of relation types to follow during traversal. |

The admin feature-flag surface also includes per-organization rollout controls
for `graph_rag`, `graph_extraction`, and `graph_explorer`. The graph
observability dashboard combines extraction health, entity/relation quality,
GraphRAG latency, fallback usage, and daily trend snapshots so admins can
roll out safely and spot regressions early.

### 2.6 Docker Compose image

| Variable | Default | Description |
|----------|---------|-------------|
| `NEO4J_IMAGE` | `neo4j:5-community` | Neo4j image. Use `neo4j:5-enterprise` for `NODE KEY` constraint support. |
| `NEO4J_HEAP_INITIAL` | `256m` | JVM initial heap. |
| `NEO4J_HEAP_MAX` | `1G` | JVM max heap. |
| `NEO4J_PAGECACHE` | `256m` | Page cache size. |
| `NEO4J_MEMORY_LIMIT` | `2g` | Container memory limit. |

---

## 3. Extraction pipeline

Graph extraction runs as a stage inside the Celery document processing task, after chunking and embedding are complete. The full sequence for a single document is:

```
1. mark  graph_extraction_status = pending
2. clear prior graph facts for this document (re-index only)
3. mark  graph_extraction_status = extracting
4. create ExtractionRun node (status = running)

── Entity extraction ────────────────────────────────────────────
5. batch chunks → LLM (JSON mode, temperature 0)
   Response: { "entities": [ { type, name, original_name, aliases,
                                language, confidence, evidence_span,
                                source_chunk_index } ] }
6. validate response against ExtractionBatchSchema (Pydantic)
   → invalid batches are counted; they never reach the graph
7. for each valid entity:
   a. derive deterministic entity_id = UUID5(org + type + name)
   b. if FEATURE_ENABLE_ENTITY_RESOLUTION: resolve against existing records
      (one read per entity)
   c. collect an Entity row, an EntityAlias row (source mention) and, when the
      chunk is known, an Evidence row (Chunk → Entity) with provenance fields
   then write them with UNWIND batches (0.6.0, R06-10): all Entity rows, then the
   evidence links (they MERGE the Chunk node), then the aliases (they MATCH their
   entity and the chunk, and write MENTIONS); one write transaction per
   GRAPH_WRITE_BATCH_SIZE rows of each kind. Before 1.4.0 (R14-01) aliases were
   written before the evidence, so a document's first run dropped its MENTIONS
   edges; re-extracting a document (graph reindex) writes them

── Relation extraction (if FEATURE_ENABLE_RELATION_EXTRACTION) ──
8. batch chunks again with entity context → LLM
   Response: { "relations": [ { from_entity_name, to_entity_name,
                                 rel_type, confidence, evidence_span,
                                 source_chunk_index } ] }
9. validate against RelationExtractionBatchSchema
10. resolve entity names to UUIDs from the name→id lookup built in step 7
    → relations referencing unknown entities are counted and skipped
11. derive deterministic relation_id = UUID5(org + from_id + rel_type + to_id)
12. MERGE typed relationship edges in Neo4j with evidence, in UNWIND batches
    (one transaction per batch, one statement per relationship type inside it)

── Finalise ─────────────────────────────────────────────────────
13. update ExtractionRun (status = completed, entity_count)
14. mark  graph_extraction_status = completed
```

### Deterministic IDs

Both entity and relation IDs are UUID5 (namespace + content key), so the same logical entity or relationship extracted from different documents always maps to the same Neo4j node/edge. This makes MERGE idempotent and enables cross-document deduplication without a separate reconciliation step.

- **Entity ID**: `UUID5(namespace, "{org_id}:{entity_type}:{name.lower().strip()}")`
- **Relation ID**: `UUID5(namespace, "{org_id}:{from_entity_id}:{rel_type}:{to_entity_id}")`

### Batched writes and extraction concurrency (0.6.0, R06-10)

Ingestion no longer opens one Neo4j write transaction per entity, alias, evidence link
and relation. The repository batch methods (`upsert_entities_batch`,
`upsert_entity_aliases_batch`, `link_evidence_batch`,
`create_relations_with_evidence_batch`, wrapped by `GraphService`) run the same Cypher as
the single-item methods under `UNWIND $rows AS row`: the same MERGE keys and
deterministic ids, the same ON CREATE / ON MATCH rules and provenance fields. Each batch
binds one `$organization_id`, set on every node and relationship it writes (HAS_ALIAS,
MENTIONS and EVIDENCE_FOR now carry it too). A document with `n` rows of a kind takes
`ceil(n / GRAPH_WRITE_BATCH_SIZE)` write transactions for that kind. A failed batch is
logged (`graph.batch_write.failed`), counted in
`rudix_graph_write_batches_total{kind,outcome="failed"}` and skipped, like a failed
single write before; the wrappers return 0 when the graph is unavailable. The
single-item methods stay for the admin endpoints.

| Variable | Default | Description |
|----------|---------|-------------|
| `GRAPH_WRITE_BATCH_SIZE` | `200` | Rows per UNWIND write transaction (1–10000). |
| `ENTITY_EXTRACTION_MAX_CONCURRENT_BATCHES` | `1` | Entity extraction LLM batches in flight per document (1 = sequential, as before). |
| `RELATION_EXTRACTION_MAX_CONCURRENT_BATCHES` | `1` | Same for relation extraction. |

Results of concurrent batches are merged in batch order, so the output does not depend
on which call finishes first. Raise the concurrency only within the provider's rate
limits.

Entity resolution still reads the graph once per entity, and those reads happen before
the run's writes land. Within one document, an entity can therefore no longer
auto-merge into a fuzzy variant first seen in the same document (exact duplicates still
merge through their deterministic ids; matches against earlier documents are
unchanged). Resolution is off by default.

### Token use of the extraction calls

A document's text is sent twice by default: once for entities, once for relations. Two
switches, set one by one or by the token profile (docs/03, "Token profiles"):

| Variable | Default | Description |
|----------|---------|-------------|
| `GRAPH_EXTRACTION_SKIP_UNLINKABLE_CHUNKS` | `false` | The relation pass leaves out chunks with fewer than two known entities. Fewer chunks also changes which chunks share a batch. |
| `GRAPH_EXTRACTION_COMBINED_ENABLED` | `false` | One call per batch returns entities and relations. Relations pass the same validation and entity lookup; a batch with invalid relations keeps its entities. |

### Provenance on graph rows (1.4.0, R14-01)

Entity, alias, evidence and relation rows written by ingestion carry:

| Property | Value |
|---|---|
| `workspace_id` | The organization id (a Rudix workspace is an organization). |
| `source_connector` | The connector provider key (for example `jira`, `google_drive`) for documents ingested by a connector; unset for uploads. Read once per run from `external_items` → `connector_connections` → `connector_providers`, filtered by the document's organization; a failed read leaves it unset and logs `graph.provenance.connector_lookup_failed` (ids and error class only). |
| `document_version_id` | The document's `current_version_id` (evidence links). |

Alias ids do not include the connector, so ids written before 1.4.0 stay the same.

---

## 4. Entity types

The LLM is constrained to these 14 types. Extractions that reference any other type are rejected by schema validation.

| Type | Description |
|------|-------------|
| `vendor` | Third-party supplier or service provider |
| `customer` | Organisation or person receiving goods/services |
| `policy` | Internal or external policy document |
| `control` | Security, compliance, or operational control |
| `contract` | Agreement between parties |
| `risk` | Identified risk item |
| `product` | Software, hardware, or service product |
| `project` | Named initiative or project |
| `person` | Individual human |
| `system` | IT system or platform |
| `process` | Business or operational process |
| `ticket` | Issue tracker or work-management ticket |
| `date` | Specific date or time period |
| `obligation` | Regulatory or contractual obligation |

---

## 5. Relationship types

| Type | Meaning |
|------|---------|
| `MENTIONS` | Document mentions an entity (generic, used when no stronger type applies) |
| `OWNS` | Owner → owned entity |
| `RELATES_TO` | General association (directional) |
| `COVERS_CONTROL` | Policy or contract covers a control |
| `CONTAINS_OBLIGATION` | Contract or policy contains an obligation |
| `PROVIDES_SERVICE_TO` | Vendor provides service to customer |
| `SUPERSEDES` | Newer version replaces older |
| `AFFECTS` | Risk or change affects entity |
| `DEPENDS_ON` | System or process depends on another |

Relations below `RELATION_CONFIDENCE_THRESHOLD` receive `status = low_confidence` and are excluded from GraphRAG traversal by default. Admins can review and promote them via `PATCH /admin/graph/relations/{id}/status`.

### Document relations (1.4.0, R14-02)

Document-level relationships (`HAS_CHUNK`, `VERSION_OF`, `SUPERSEDES`, `DUPLICATE_OF`,
`NEAR_DUPLICATE_OF`, `IN_COLLECTION`, `IN_FOLDER`, `CHILD_OF`, `HAS_TOPIC`, `REFERENCES`,
`SIMILAR_TO`, `SHARES_ENTITY`, `CO_CITED_WITH`) are a separate vocabulary from the entity
relations above: the admin relation API does not accept them.

Edge model (`app/domains/graph/schemas/document_relations.py`): a `DocumentRelation` has a
type, `from_id` and `to_id` (node keys; the endpoint labels follow from the type, for example
`HAS_CHUNK` is `Document → Chunk` and `CHILD_OF` is `Folder → Folder`), a `source`
(`metadata`, `text`, `similarity`, `usage`, `llm`), a `confidence` in `[0, 1]`, and up to 16
scalar properties (lower_snake_case names, strings up to 512 characters, lists up to 32
scalars of one type, since Neo4j stores only homogeneous lists; the base fields cannot be
overwritten). `relation_id` is a UUID5 of organization,
type and endpoints, so the same relation always has the same id. `SIMILAR_TO`,
`SHARES_ENTITY`, `CO_CITED_WITH` and `NEAR_DUPLICATE_OF` are stored once with the smaller id
first. Every relationship carries `organization_id`, `relation_id`, `source`, `confidence`,
`created_at`, `updated_at`. Relations hold identifiers and small values only, never text.

Writes (`repositories/document_relation_repository.py`): one `UNWIND $rows` statement per
type, one write transaction per `GRAPH_WRITE_BATCH_SIZE` rows (`run_write_batches`, metric
kinds `document_relation` and `document_relation_delete`). Endpoints and relationships are
`MERGE`d on their keys and `relation_id` with a single bound `$organization_id`; a property
set to null is removed. Deletes match by `relation_id` and the organization. Endpoint nodes
that do not exist yet are created with their key only (a `Chunk` also gets
`source_document_id`).

Sync (`services/graph_relation_service.py`): `GraphRelationService.sync_document(session,
organization_id, document_id)` asks each registered builder for the relations Postgres
implies for the document, reads the relations of the builders' types that touch the
document, and writes only the difference (new or changed relations upserted, relations
Postgres no longer implies deleted, equal ones skipped). It returns counts only
(`created`, `updated`, `deleted`, `unchanged`, `rejected`, `write_batches`,
`failed_batches`) and a status. `created`, `updated` and `deleted` count rows whose batch
committed; the rows of a failed batch appear only in `failed_batches`:

| Status | Meaning |
|---|---|
| `synced` | Every needed write committed, or nothing was needed |
| `partial` | A write batch or a builder failed; the next sync finishes the delta |
| `failed` | The graph could not be read; nothing was written |
| `graph_unavailable` | Graph disabled or Neo4j unreachable; Postgres is not read |

Safety rules: a retry after success writes nothing; a builder owns its types and must return
every relation of those types that touches the document in either direction, and only owned
types are diffed (a metadata sync never removes similarity edges); the exception is a builder
marked `outgoing_only` (`references`, R14-05), whose relations belong to their start
document: it returns only the document's outgoing relations, a row of its types that does
not start at the document is dropped (`rejected`), and a stored relation of its types that
ends at the document is neither written nor deleted by this document's sync (unless the
document is gone, when every relation touching it is deleted); a failed builder's types
are neither written nor deleted in that run; a row naming another organization, or a type its
builder does not own, is dropped (`rejected`) before any write; a document that no longer
exists in the organization keeps no relations after a sync. Relations that do not touch the
document (`CHILD_OF`) are read by id so they are only written when missing or changed, and a
document sync never deletes them.

Known limits until R14-04: Neo4j Community has no uniqueness constraints (D9), so two
concurrent syncs that `MERGE` the same edge or node can create a duplicate; syncs must be
serialised per organization or document pair, and the consistency check should report and
repair duplicate `relation_id` edges. The service checks the organization of every row but
not that a `Document` endpoint exists in it, so builders must resolve endpoints through
organization-scoped repositories.

### File relations without Neo4j

With `DOCUMENT_RELATIONS_ENABLED` (default on) `document_relations` in PostgreSQL is the primary
store and the one the API, chat and agent tools read. With `ENTERPRISE_GRAPH_ENABLED` the same
sync also writes a copy to Neo4j; when only that copy fails, the sync is `partial` and the repair
task retries. Where the sections below say "the graph", this store is meant. The read rules are
the same (`repositories/stored_relation_queries.py`): every document reached must be in the
caller's readable set, at every step of a walk.

| Built without Neo4j | Only with Neo4j |
|---------------------|-----------------|
| `REFERENCES`, `SUPERSEDES`, `VERSION_OF`, `AMENDS`, `DUPLICATE_OF`, `NEAR_DUPLICATE_OF`, `PART_OF`, `SHARES_IDENTIFIER` | `IN_COLLECTION`, `IN_FOLDER`, `CHILD_OF`, `HAS_TOPIC`, `CO_CITED_WITH`, `SIMILAR_TO`, `SHARES_ENTITY` |

- **Names and mentions** (`document_link_keys`, `services/link_keys.py`): each document stores
  hashes of its file name, titles, title without version, document numbers and link, and of
  what its text and its connector item name. Matching is one index lookup. A new name queues a
  sync of the documents that already mention it (also through the full-text index for titles in
  plain prose), so the upload order does not matter.
- **Titles in plain prose** (`extraction/title_phrases.py`): a capitalized phrase counts when it
  begins like the name of a document and matches it in full. At least two words; at the start of
  a sentence two capitalized ones. Arabic and Persian titles need quotes, a file name, a number
  or a link.
- **Versions**: a version word with a number ("v2", "Fassung 3", "الإصدار 2") orders files with
  the same remaining name. Years and quarters are part of the name. Without a number, one name
  counts only with mostly the same sentences. Exact copies stay out of the chain.
- **Stated relations** (`extraction/reference_intent.py`): "This guide replaces X" gives
  `SUPERSEDES`, "Amendment to X" gives `AMENDS`, in six languages. "Replaces" needs a sentence
  about the document itself with the name right after the verb.
- **Parts**: a connector item whose parent is another document's item gives `PART_OF`. Links the
  source records (ticket links, parents, repository issues) give `REFERENCES`.
- **Same number**: a document number in at most 8 files gives `SHARES_IDENTIFIER`. Standards,
  algorithms and periods ("ISO-27001", "SHA-256", "Q1-2025") are not document numbers.
- **`same_owner`** on version, replacement and amendment relations says that both files came from one person or one
  connection. Chat removes an old text only then, or when a person set the link.

Benchmark: `PYTHONPATH=. python scripts/graph_relations_benchmark.py` in `backend`; numbers and
limits in `docs/roadmap/KNOWLEDGE_GRAPH_PLAN.md`.

### Metadata relations (1.4.0, R14-03)

Seven builders in `app/domains/graph/services/relation_builders/` read Postgres only (no
model call, no Qdrant) and return the relations the data already implies. Every query is
filtered by the document's organization, and the other endpoint is read inside it.

| Builder | Types | Source | Notes |
|---|---|---|---|
| `versions` | `SUPERSEDES`, `VERSION_OF` | `documents.superseded_by_document_id`; same file name (case-insensitive), different content | `SUPERSEDES` runs replacement to old document. `VERSION_OF` runs newer to the immediately preceding upload, confidence `0.7`: `document_versions` rows belong to one document, so a file name match is the closest cross-document signal. Exact duplicates are never versions. |
| `duplicates` | `DUPLICATE_OF` | `duplicate_of_document_id`; equal `checksum` | Duplicate to original; the earliest upload with a checksum is the original. |
| `collections` | `IN_COLLECTION` | `collection_documents` | Archived collections and collections of another organization are skipped. |
| `folders` | `IN_FOLDER`, `CHILD_OF` | connector `external_items.provider_parent_id` | Folder id is derived from organization, connection and provider id. The parent chain is walked up to 20 levels. Uploads have no folder. |
| `topics` | `HAS_TOPIC` | `document_metadata` of active `select` and `multi_select` fields | Topic id from organization, field name and value (case-insensitive); the relation carries `field_key` and `value`. |
| `near_duplicates` | `NEAR_DUPLICATE_OF` | shared `chunk_hash` of text chunks | Overlap is shared hashes over the larger document's distinct hashes, compared in the database; properties `overlap`, `shared_chunks`. Exact duplicates are skipped. |
| `co_citations` | `CO_CITED_WITH` | `citations` of the same answer | Source `usage`; property `count` (answers citing both). |

Each builder returns at most `GRAPH_RELATIONS_MAX_PER_BUILDER` (50) relations per document
(for `references`, at most that many outgoing edges; edges into the document do not count).
Settings: `GRAPH_NEAR_DUPLICATE_THRESHOLD` (0.8), `GRAPH_NEAR_DUPLICATE_MIN_CHUNKS` (3),
`GRAPH_CO_CITATION_MIN_COUNT` (2). `HAS_CHUNK` and node properties (`title`, `name`, `value`
of `Document`, `Collection`, `Topic`) are not written by this release step; nodes carry
their key only, and `HAS_TOPIC` carries the value on the relation.

When the syncs run:

- **Ingestion**: stage `graph_relations` runs after `graph_extract` (task
  `documents.graph_relations`, graph queue) for persisted runs (not evaluation re-ingest),
  also on reindex. It needs `ENTERPRISE_GRAPH_ENABLED` only; entity extraction may be off.
  With the graph disabled it records `skipped`. It never fails the document or the run.
- **Changes outside ingestion**: collection membership (including dynamic collections),
  taxonomy values, trust status (also the superseding document), version promotion,
  connector move or rename, and new citations of an answer that cites two or more documents
  queue task `documents.graph_relations_sync` through the outbox. The row is delayed to the
  end of the current `GRAPH_RELATIONS_DEBOUNCE_SECONDS` window (default 300) with a dedupe
  key of document and window, so any number of changes collapse into one sync after the
  window closes; the `outbox.relay` beat task publishes it. Organization ids come from the
  document rows, never from the caller. One event queues at most
  `GRAPH_RELATIONS_EVENT_MAX_DOCUMENTS` (200) documents.

Outcome: `documents.graph_relations_status` (`completed`, `partial`, `failed`, `skipped`,
`NULL` before the first sync; migration `20261204_0001`, nullable column, downgrade drops
it) and stage metrics with counts only. Logs carry ids, counts and the exception class,
never text.

### References from text (1.4.0, R14-05)

The `references` builder (`REFERENCES`, Document to Document, source `text`) finds what a
document says about other documents and writes it to `document_references` (migration
`20261204_0002`). No model call by default; it runs inside the same syncs as the metadata
builders (ingestion stage `graph_relations`, debounced `documents.graph_relations_sync`), and
a version change re-derives it.

What is read:

- **Hyperlinks** of PDF (link annotations) and DOCX (external hyperlinks) files, taken at
  extraction by `store_reference_links` into `documents.reference_links` (best effort, capped by
  `GRAPH_REFERENCE_MAX_LINKS`). Links are normalized (lower-case host, no user info, no
  fragment, no trailing slash) and only identifier-like query keys (`id`, `pageId`, `docId`,
  `fileId`, `itemId`) are kept, so tokens are never stored.
- **The document's text chunks** (text chunks of level 0 or flat, latest index version per
  position, at most `GRAPH_REFERENCE_MAX_TEXT_CHARS`): URLs, file names (`x.pdf`, `.docx`,
  `.txt`), titles after a cue ("see", "refer to", "per", "as described in", "in accordance
  with", "pursuant to", "supersedes", "replaces", ...) either quoted or as capitalized words,
  and identifiers matching `GRAPH_REFERENCE_IDENTIFIER_PATTERNS`. At most
  `GRAPH_REFERENCE_MAX_MENTIONS` mentions per document.

How a mention is matched (same organization only, active documents only, never itself):

| Kind | Matches | Confidence |
|---|---|---|
| `url` | normalized URL of a connector item (`external_items.source_url`) or `documents.source` | 0.95 |
| `filename` | the file name, case-insensitive | 0.90 |
| `exact_title` | the file name without extension, exactly | 0.90 |
| `identifier` | an identifier found in the file name (case and separators ignored) | 0.85 |
| `normalized_title` | the title with case, punctuation and underscores ignored | 0.75 |

For a capitalized title the longest phrase is tried first, then shorter prefixes. The first
tier with a hit wins. One hit is `resolved` and becomes an edge. Several hits are `pending`
candidates (confidence 0.4, at most 5 per mention): not an edge and not traversed. The edge
properties are `match`, `anchor` (the matched string, at most 200 characters), `page_number`,
`chunk_id`, and `reviewed` once approved. Titles and file names are read from at most
`GRAPH_REFERENCE_MAX_INDEX_DOCUMENTS` (20000, most recent first) documents of the organization.

Ownership and cap: a `REFERENCES` edge belongs to its source document. The builder returns the
document's outgoing edges only, the strongest `GRAPH_RELATIONS_MAX_PER_BUILDER` (50) of them
(confidence, then row id), and the sync never writes or deletes the edges into the document:
the sources' own syncs do. So a hub document cited by hundreds of others keeps its own
references, and the edges into it do not depend on which document synced last. When the
document is deleted (or on its way out), its sync removes edges in both directions. Remaining
limit: a source with more than 50 resolved references keeps only its 50 strongest as edges
(the rest stay in `document_references` and return when stronger ones disappear), and an
edge into a document appears only after the source's sync, so a source scanned before its
target existed gets the edge at its next sync (a change, a reindex or the R14-10 backfill).

Review (the F138 pattern): `GET /admin/graph/reference-candidates` lists references by status
(default `pending`), `POST /admin/graph/reference-candidates/{id}/decision` approves
(edge, confidence at least 0.9, the other pending targets of the mention are rejected) or
rejects (kept out of later scans, even if the mention disappears and returns). Owner or admin,
organization-scoped, audit action `admin.graph.reference.decided`, and the source document's
sync is queued. There is no admin page yet; the endpoints are the view's contract.

### Similarity relations (1.4.0, R14-06)

Two builders run in the same relation sync (after `graph_extract`, so entity evidence exists).

`SIMILAR_TO` (source `similarity`, symmetric, `confidence` and property `score` = cosine
score): the builder averages the document's chunk vectors (active chunk collection, current
`DOCUMENT_INDEX_VERSION`, at most `GRAPH_SIMILAR_MAX_CHUNKS`, normalised) and stores one
point per document in the Qdrant collection `GRAPH_DOCUMENT_VECTORS_COLLECTION` (default
`document_vectors`; `_<size>` is appended when the vector size differs from
`QDRANT_VECTOR_SIZE`, so a model change never meets a collection of another size). The
collection is created on first use. The point id is a UUID5 of organization and document;
the payload holds `organization_id`, `document_id`, `index_generation`, `vector_hash` and
`chunk_count`, never text. Every search carries the organization filter and the
active `index_generation`; a delete filters on organization and document only. A hit naming another organization is dropped, and every
neighbour is confirmed in Postgres inside the organization (not deleted or on its way
out) before it becomes an endpoint.

Known gaps (to be closed by the R14-10 backfill): the vector hash is stored before the
neighbour-refresh outbox rows are committed, so a failed commit can leave neighbours
unrefreshed until the next backfill; the mutual-neighbour checks read the other side's
raw top list before the Postgres active-document filter, and the `SHARES_ENTITY`
mutual check issues up to `cap` sequential graph reads per sync.

Neighbour rule: the best `GRAPH_SIMILAR_TOP_K` (5) with score at least
`GRAPH_SIMILAR_MIN_SCORE` (0.8). Candidates past the top k (up to k x
`GRAPH_SIMILAR_CANDIDATE_FACTOR`) are kept only when the document is among their own top
k, so the symmetric edge set is the same whichever side syncs and two documents do not
delete each other's edge. A hub document ranked below that window by a neighbour that
itself ranks it in its top k can lose the edge until that neighbour syncs again; the
repair task and the next change correct it.

Refresh: the vector is rewritten only when its hash or generation changed. On a change the
document's previous and new neighbours get a debounced sync (reason `similarity_changed`),
which rebuilds their top-k lists; those syncs change no vector and queue nothing, so there
is no cascade. A document without chunk vectors loses its point and its edges.

Repair: the beat task `documents.graph_relations_repair` (every
`GRAPH_SIMILARITY_REPAIR_INTERVAL_SECONDS`, 3600) re-queues up to
`GRAPH_SIMILARITY_REPAIR_BATCH_SIZE` (50) indexed documents whose `graph_relations_status`
is `failed` or `partial`, oldest first (a sync that fails when Qdrant or Neo4j is down).
A model or generation change is handled by the document's next sync (the generation is
part of the stored point); a full re-derivation is the R14-10 backfill.

`SHARES_ENTITY` (source `metadata`, symmetric): documents whose chunks are `EVIDENCE_FOR`
at least `GRAPH_SHARES_ENTITY_MIN_ENTITIES` (3) of the same entities, strongest first,
capped at `GRAPH_SHARES_ENTITY_MAX_PER_DOCUMENT` (25); past the cap a document stays only when this document is in its own top 25, so the symmetric edge set does not depend on which side synced last (one extra graph read per such candidate). Properties `entity_count` and
`top_entity_ids` (at most `GRAPH_SHARES_ENTITY_TOP_ENTITIES`, identifiers only, no names).
The Cypher anchors every node on `$organization_id`; a failed read keeps the existing
edges. Entities that appear in a very large number of documents are not discounted yet.

`GRAPH_SIMILARITY_ENABLED=false` makes the `SIMILAR_TO` builder return nothing (existing
edges are removed at the next sync) and touches no Qdrant. Both builders are read-only for
users: edges are visible only through the R14-07 reads, which filter by document access.

Optional utility pass: `GRAPH_REFERENCE_UTILITY_RESOLUTION=true` lets the organization's
`utility` model (its own key when set, R11-07) pick among a mention's candidates, at most
`GRAPH_REFERENCE_UTILITY_MAX_CALLS` (5) mentions per sync, each call limited to
`GRAPH_REFERENCE_UTILITY_TIMEOUT_SECONDS` (20). The mention and file names are
untrusted: they go between random context markers, and the answer is used only as a whole
number inside the candidate range. A pick becomes `resolved` with match `utility`,
confidence 0.7 and relation source `llm`; no pick leaves the candidates. A mention already
seen is not asked again. Calls are traced under task type `utility`; no usage event per
document is written for this pass yet.

Sync details: a sync diffs every stored edge of its types that touches the document, so the
builder returns outgoing edges from this scan and incoming edges from the stored rows of other
documents. `run_relation_sync` now commits the session after the graph write so the rows a
builder stored are kept. Turning `GRAPH_REFERENCES_ENABLED` off makes the next syncs remove the
document's `REFERENCES` edges (stored rows stay for the later re-enable). Logs carry ids,
counts and the exception class, never a link, anchor or text.

Limits: documents extracted before this release have no stored links until re-extracted (text
mentions work at once); title matching needs the cue words above (an uncued title is not found);
a document is scanned when it is synced, against the documents that exist then, so a document
uploaded later is not linked from earlier documents that mention it, a resolved match is not
demoted when a second document with the same title arrives, and a renamed target keeps its old
match, until the source is synced again or backfilled (follow-up: R14-10 backfill or periodic
rescan); a wrong unique match cannot be rejected yet (review endpoints decide pending rows
only); the admin review page is a follow-up (backend endpoints only so far).
Not run against a live Neo4j yet (see the R14-11 pass).

Deletion and version changes: see section 7 (R14-04).

### Reads (1.4.0, R14-07)

`repositories/document_relation_queries.py` holds the three reads; R14-08 (API) and R14-09
(retrieval, agent tools) build on them. They traverse only the document-to-document types
(`VERSION_OF`, `SUPERSEDES`, `DUPLICATE_OF`, `NEAR_DUPLICATE_OF`, `REFERENCES`, `SIMILAR_TO`,
`SHARES_ENTITY`, `CO_CITED_WITH`) and return identifiers, types, scores and the relation's
small properties; titles and text come from Postgres.

| Read | Shape | Caps |
|---|---|---|
| `related_documents(org, document_id, types, allowed_document_ids, limit)` | One hop, anchored on the `Document(organization_id, document_id)` key index; score = type weight x confidence / (1 + age_days / `GRAPH_RELATION_RECENCY_DAYS`), age from the relation's `updated_at` | `LIMIT` at most `GRAPH_RELATION_QUERY_MAX_LIMIT` (50) |
| `relation_path(org, a, b, max_hops)` | `shortestPath` over the allowlisted types | at most 3 hops |
| `neighbourhood(org, document_ids, depth, limit)` | Documents within 1 or 2 hops of up to 50 seeds, best path score per document, then the relations among seeds and found documents | depth at most 2, nodes at most the max limit, edges 4 x limit |

Type weights: `SUPERSEDES`, `VERSION_OF` 1.0; `DUPLICATE_OF`, `REFERENCES` 0.9;
`NEAR_DUPLICATE_OF` 0.8; `SIMILAR_TO` 0.7; `SHARES_ENTITY`, `CO_CITED_WITH` 0.6. Relations
below `GRAPH_RELATION_MIN_CONFIDENCE` (0.5) are not traversed, so `REFERENCES` candidates
(0.4) are skipped while resolved matches (0.7 and above) are followed.

Permission rule: every `Document` a read reaches, the far end of a hop and every node of a
path, must be in `allowed_document_ids`; `None` means the caller may read the whole
organization, and an empty list reads nothing. The predicate is part of the traversal, so a
path never runs through an unreadable document. A read for a document the caller cannot read
returns nothing without touching the graph. Every node and relationship is bound to
`$organization_id`. Types are interpolated only from the fixed vocabulary; everything else is
a parameter. Each query carries the `NEO4J_QUERY_TIMEOUT_SECONDS` timeout (10 s default),
also enforced around the session. A failed read is logged with the exception class and
raised as `GraphReadFailed` (a generic message), never returned as "no relations".

Cache (`services/document_relation_read_service.py`): `related_documents` is cached in Redis
for `GRAPH_RELATION_CACHE_TTL_SECONDS` (300; 0 turns it off) under the organization scope,
keyed by document, types, a hash of the caller's readable document ids (`org` for
organization-wide access), the document's graph version, the limit and the confidence floor.
The graph version is a per-document counter in the state Redis
(`repositories/document_graph_versions.py`): `sync_document` bumps it for the document and
for the other end of every relation it wrote or deleted, and a document delete bumps the
document and its former neighbours. Version keys expire after seven days (set when the key
is created, refreshed by every bump), so keys of deleted or unread documents do not build up;
a re-created key starts from the clock, so an expiry only costs a cache miss. Failed reads are
not cached; a Redis failure reads the graph. Cache hits and misses are counted in `rudix_cache_hits_total` and
`rudix_cache_misses_total` with namespace `graph_related_documents`. `relation_path` and
`neighbourhood` are not cached.

Query plans: the plan asks for `PROFILE`-checked plans in this document. They have not been
captured yet, because no live Neo4j ran in this package (no Docker). Expected shape, to
confirm in the R14-11 `make up-graph` pass: `related_documents` starts with a
`NodeIndexSeek` on `Document(organization_id, document_id)` followed by an `Expand(All)`
over the typed relationships; `relation_path` seeks both endpoints and runs
`ShortestPath`; `neighbourhood` seeks the seeds and runs a `VarLengthExpand` bounded by the
depth. Record the real plans and the latency figures here once measured; the exit criterion
(p95 under 150 ms warm, 500 ms cold) is a target until then.

Limits: `neighbourhood` enumerates paths before it aggregates, so a hub document at depth 2
costs up to the per-builder caps squared (50 x 50 per type); the per-type caps keep this
bounded. Recency uses the relation's last change, not the document's dates (`Document` node
properties are not written yet).

Limits: syncs are not serialised per document yet (R14-02 note: Community has no uniqueness
constraints, so two concurrent syncs of one document can duplicate an edge until the R14-01
consistency repair runs); the document's own `HAS_CHUNK` edges and `Document` node
properties come with later packages; the Cypher has been run against the in-memory fake only
and needs one pass against `make up-graph` before release. Known limits: archiving a collection
and deleting or deactivating a metadata field queue no sync, so affected documents keep a stale
`IN_COLLECTION` or `HAS_TOPIC` edge until their next sync or the backfill; capped symmetric
relations (`CO_CITED_WITH`, `NEAR_DUPLICATE_OF`, checksum `DUPLICATE_OF`) can flap for a pair
that is inside one document's cap but outside the other's (only past 50 relations per
document); the `superseded_by_document_id` and `lower(filename)` lookups are not index-backed
(tracked for R14-10 or R14-11).

---

## 6. Entity resolution

Entity resolution deduplicates entities across documents by scoring incoming extractions against existing canonical records in Neo4j.

### Scoring signals

| Signal | Max score | Notes |
|--------|-----------|-------|
| Exact source external ID | 1.00 | Connector-assigned stable ID matches |
| Exact normalised name | 0.98 | After diacritic removal, lowercasing, punctuation strip |
| Similar name | 0.90 × similarity | SequenceMatcher ratio ≥ 0.9 |
| Alias match (canonical name) | 0.96 | Input name matches an existing alias |
| Alias match (alias set) | 0.95 | Input alias matches any existing alias |
| Embedding similarity | blended 35 % | Optional, when embedding is provided |

### Decision thresholds

```
score ≥ ENTITY_RESOLUTION_AUTO_MERGE_THRESHOLD (0.88)
  → status = auto_merged  → reuse existing entity_id

score ∈ [ENTITY_RESOLUTION_REVIEW_THRESHOLD (0.65), 0.88)
  → status = review  → new entity_id, flagged for admin review

score < 0.65  (or no candidates)
  → status = new  → new entity_id
```

Manual overrides are recorded as `EntityResolutionDecision` nodes (`merge` or `split` kind) and respected on subsequent extractions. A `split` decision blocks auto-merge for the affected entity pair.

---

## 7. Graph extraction lifecycle

Each document carries `graph_extraction_status` and `graph_extraction_run_id` columns in PostgreSQL.

```
┌─────────────────────────────────────────────────────────────────┐
│                    graph_extraction_status                       │
├──────────────┬──────────────────────────────────────────────────┤
│ pending      │ Queued - graph work is next                       │
│ extracting   │ LLM calls in progress                            │
│ completed    │ Entities and relations written to Neo4j           │
│ failed       │ Extraction error (see logs for run_id)           │
│ skipped      │ Feature flags disabled; no graph work performed   │
└──────────────┴──────────────────────────────────────────────────┘
```

**Writes** - while `extracting`, graph facts are written in batches (section 3); a rerun
of the same document writes the same deterministic ids, so it creates no duplicates.

**Re-extraction** - `POST /documents/{document_id}/graph/reindex` clears the previous graph facts for the document (evidence links, aliases, relations derived from it) and queues a fresh extraction. Orphaned entity nodes (no remaining evidence) are pruned automatically.

**Re-extraction keeps the document graph (1.4.0, R14-04)** - clearing entity facts removes
evidence, entity relations and aliases only. Document relations (section 5) start at a
`Document` or `Folder` node and are never matched by it, so `HAS_CHUNK`, `VERSION_OF`,
`IN_COLLECTION` and the other document relations survive a reindex; the `graph_relations`
stage then writes only what changed.

**Delete** - document deletion removes all evidence links and relation edges for that
document, then prunes orphaned entity nodes. Since 1.4.0 (R14-04) it also removes, in one
write transaction bound to the organization: every document relation touching the
`Document` node (both directions), the document's `Chunk` nodes, its `ExtractionRun` nodes,
the `Document` node itself, and the `Collection`, `Folder` and `Topic` nodes nothing points
to any more (then the parent folders that became empty, up to 16 levels). Run again, it
changes nothing. Right after the graph step (the document is `deleting` by then), the
documents it was linked to get a debounced relation sync (reason `document_deleted`), queued
in its own committed transaction so a failed metadata commit and its retry cannot lose it;
for example a `VERSION_OF` chain closes over the gap. A relation sync of a document that is `delete_requested`, `deleting`
or `deleted` has no desired relations: it removes what is left and never recreates the
node. A graph failure never blocks the delete: it is logged as stage `delete_graph` with
the exception class only, and the consistency check (section 8) reports what is left.

**Similarity vectors** - the delete also removes the document's point (regardless of the graph flags; old-size collections after a model change are an R14-10 cleanup item) from the document
vector collection (R14-06; best effort, logged as `graph.document_vector.delete_failed`).

**Version change** - a new version (`create_document_version`) queues a relation sync of
the document with every builder the relation service runs, so `VERSION_OF` is recomputed;
the text and similarity builders (R14-05, R14-06) run in the same service, so a version
change re-derives their relations too. A re-ingest of the new content runs
`graph_extract` (entity facts) and `graph_relations` again.

**Connector re-sync** - when a connector updates or creates a document, `graph_extraction_status` resets to `pending` so the graph is kept in sync with the source.

---

## 8. Neo4j schema

### Node labels

| Label | Key constraint |
|-------|---------------|
| `Entity` | `(organization_id, entity_id)` |
| `EntityAlias` | `(organization_id, alias_id)` |
| `Document` | `(organization_id, document_id)` |
| `Chunk` | `(organization_id, chunk_id)` |
| `EntityResolutionDecision` | `(organization_id, decision_id)` |
| `Collection` | `(organization_id, collection_id)` (1.4.0) |
| `Folder` | `(organization_id, folder_id)` (1.4.0) |
| `Topic` | `(organization_id, topic_id)` (1.4.0) |
| `ExtractionRun` | `run_id` |

Additional semantic labels (`Person`, `Vendor`, `Customer`, `Product`, `Project`, `Policy`, `Contract`, `Control`, `Risk`, `Ticket`, `System`, `Process`, `Obligation`) co-exist on entity nodes but are not used for key constraints.

### Schema migration

Migrations are stored in `app/domains/graph/schema.py` as `GraphMigration` objects. They are idempotent - every DDL statement uses `IF NOT EXISTS`. The API runs them at startup (`lifespan.py`) only when `GRAPH_MIGRATIONS_ON_STARTUP` allows it: unset means on in development/test and off in staging/production. In staging/production they run in the deploy migrate step (`python scripts/run_graph_migrations.py`, or `make migrate-graph` from `backend/`), which exits non-zero on failure.

Applied migrations are recorded as `__GraphMigration` nodes in Neo4j. Check migration status with:

```
GET /admin/graph/migrate
```

To re-run migrations manually:

```
POST /admin/graph/migrate
```

| Version | Adds |
|---|---|
| `0001` | Node keys for `Document`, `Chunk`, `Entity`; property indexes |
| `0002` | Chunk provenance indexes, `ExtractionRun.run_id` |
| `0003` | `relation_id` and `status` indexes per entity relationship type |
| `0004` | `EntityAlias` and `EntityResolutionDecision` keys, name indexes |
| `0005` | Document relationship graph (1.4.0, R14-01): composite key indexes for `Collection`, `Folder`, `Topic`; `Chunk(organization_id, source_document_id)`; a `relation_id` index per document relationship type (`HAS_CHUNK`, `VERSION_OF`, `SUPERSEDES`, `DUPLICATE_OF`, `NEAR_DUPLICATE_OF`, `IN_COLLECTION`, `IN_FOLDER`, `CHILD_OF`, `HAS_TOPIC`, `REFERENCES`, `SIMILAR_TO`, `SHARES_ENTITY`, `CO_CITED_WITH`); full-text indexes `entity_name_ft` on `Entity`/`EntityAlias` (`canonical_name`, `normalized_name`) and `document_title_ft` on `Document(title)` |

`0005` uses plain range and full-text indexes only, so it applies unchanged on Community
Edition. The document relationship types are a separate vocabulary
(`DOCUMENT_RELATIONSHIP_TYPES`): the admin relation API and GraphRAG traversal keep the
entity-to-entity types. Migrations only add indexes; there is no down migration. To undo
`0005`, drop its indexes by name (`SHOW INDEXES`) and delete the
`__GraphMigration {version: "0005"}` node; no data is changed.

> **Community Edition note**: `NODE KEY` constraints (migrations 0001 and 0004) require Neo4j Enterprise Edition. On Community Edition the runner creates the same composite index instead (`graph.migration.node_key_fallback`). Uniqueness is then enforced by `MERGE` on the key in every write, not by the database (decision D9 keeps Community). The consistency check below reports any duplicate key that slips through.

### Consistency check (1.4.0, R14-01)

`app/domains/graph/repositories/consistency_repository.py` counts, per organization or for
all of them:

- `duplicate_keys`: per keyed label (`Document`, `Chunk`, `Entity`, `EntityAlias`,
  `EntityResolutionDecision`, `Collection`, `Folder`, `Topic`), the keys
  `(organization_id, key)` held by more than one node;
- `orphans`: `chunks_without_document` (a `Chunk` whose `source_document_id` has no
  `Document` node), `aliases_without_entity` (no `HAS_ALIAS` from an `Entity`),
  `chunks_without_edges` (no relationship at all);
- `cross_organization_edges`: relationships whose endpoints, or the relationship's own
  `organization_id`, disagree.

The report holds counts only (no ids, names or text) and `consistent` is true when every
count is zero. Each query runs under `NEO4J_QUERY_TIMEOUT_SECONDS`, sent to Neo4j as a
transaction timeout (the server stops the query) and also bounding the client's wait for the
run and the streamed result; a failure returns `checked: false` with
`detail: consistency_query_failed`.

```bash
cd backend
.venv/bin/python scripts/check_graph_consistency.py                     # every organization
.venv/bin/python scripts/check_graph_consistency.py --organization-id <uuid>
```

The script prints the report as JSON and exits 0 when consistent (or when the enterprise
graph is disabled), 1 when it finds a problem, 2 when the check could not run.
`GET /admin/graph/health?include_consistency=true` runs it for the caller's organization
only. The organization-scoped cross-organization query is anchored on the organization's
nodes of each keyed label (`Document`, `Chunk`, `Entity`, `EntityAlias`,
`EntityResolutionDecision`, `Collection`, `Folder`, `Topic`), so its cost follows the
organization's size rather than the whole deployment's. Because of that anchoring the scoped
count does not see edges between two unkeyed nodes (`ExtractionRun`, `Community`, ...), nor
a relationship stamped with the caller's `organization_id` whose endpoints both belong to
another organization; the script without `--organization-id` counts both. The check runs 12
queries one after another (8 duplicate-key, 3 orphan, 1 cross-organization), each bounded by
`NEO4J_QUERY_TIMEOUT_SECONDS`, so one health request with `include_consistency=true` can
take up to 12 times that timeout in the worst case. The script without
`--organization-id` scans every relationship of every tenant: run it off peak on large
graphs.

---

## 9. GraphRAG retrieval

When the graph layer is available, the chat retrieval path augments the standard Qdrant semantic search with graph-sourced context:

```
User question
    │
    ├── Qdrant vector search  →  top-k chunks (standard)
    │
    └── GraphRAG expansion
            │
            ├── Extract entity names from question (name match + alias lookup)
            ├── Traverse Neo4j up to GRAPH_RAG_MAX_HOPS hops via
            │   allowed relation types
            ├── Filter by GRAPH_RAG_CONFIDENCE_THRESHOLD
            ├── Collect up to GRAPH_RAG_MAX_CHUNKS evidence-backed chunks
            └── Merge with Qdrant results (deduplication by chunk_id)
```

If Neo4j is unavailable, the GraphRAG stage is skipped and the answer is generated from Qdrant results alone - no error is returned to the user.

Since 1.4.0 (R14-07):

- **Seed lookup** uses the `entity_name_ft` full-text index (`GRAPH_ENTITY_LOOKUP_MODE=fulltext`,
  default): every term of the normalized name is required as a prefix (`+acme* +corp*`;
  only word characters reach Lucene), the organization predicate is added after the index
  lookup, and at most 1,000 index hits are read before it (the index spans every
  organization, so a very common name in other organizations can crowd out hits). When the
  index query fails (for example migration `0005` has not run) or returns nothing (a
  mid-word substring such as `corp` in `AcmeCorp` matches no whole-term prefix), the
  `CONTAINS` scan runs in the same session; `contains` forces the scan. The same lookup
  serves the member graph explorer search (`GET /graph/entities?query=`), so its results are
  ranked by index score first and fall back to the scan the same way.
- **Permissions**: with the caller's readable document ids, an entity (seed or related) is
  returned only when a chunk of a readable document is `EVIDENCE_FOR` it, and an alias only
  when its `source_document_id` is readable. No readable document means no lookup at all
  (reason `no_readable_documents`). `None` (organization-wide access) keeps the organization
  filter only. Evidence reads (`get_evidence_for_entities`) follow the same rule at the
  repository level: `document_ids=None` reads the organization, an empty list reads nothing.
  The explorer surfaces (entity search, neighbours) do not pass a readable set yet
  (follow-up for R14-08/R14-09).
- **Known limit, intermediate entities**: the multi-hop traversal checks readability on the
  seed and on the returned (`related`) entity only. Entities between them on a path are not
  checked, so an entity supported only by unreadable documents can still connect two
  readable entities. Its name is never returned, but the hop count (and so the ranking) can
  reflect a connection that runs through hidden evidence. Checking every node of the path
  is left for a later package, once the R14-11 live pass has measured its query cost.
- The multi-hop traversal's relation-type filter is joined to its `WHERE` with `AND`; before
  1.4.0 a second `WHERE` made the query invalid whenever the allowlist was set, so related
  entities were silently empty.
- **Concurrency**: the graph branch opens its own Postgres session and runs alongside the
  vector and keyword branches (`GRAPH_RETRIEVAL_CONCURRENT=true`, default); each Neo4j read
  opens its own session. `false` keeps the earlier order (after the query branches, on the
  caller's session).

Debug metadata in the chat response includes `graph_context_enabled`, `graph_entity_count`, and `graph_chunk_count` when graph expansion ran.

---

## 10. API reference

### Member endpoints (authenticated, org-scoped)

All endpoints return `503 enterprise_graph_unavailable` when the graph layer is disabled or unreachable.

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/graph/entities` | Search entities. Filters: `query`, `entity_type`, `min_confidence`, `source_document_id`, `source_connector`, `rel_type`, `relationship_direction`. Pagination: `skip`, `limit` (max 200). |
| `GET` | `/graph/entities/{entity_id}` | Entity detail: aliases, evidence, relationships, connected documents and entities. |

### Document lifecycle endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/documents/{document_id}` | Includes `graph_extraction_status` and `graph_extraction_run_id`. |
| `POST` | `/documents/{document_id}/graph/reindex` | Queue a graph-only re-extraction. Clears prior facts for the document first. |

### Admin endpoints (owner / admin role)

#### Health and migration

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/admin/graph/health` | Neo4j connection status and version. `include_consistency=true` (default false) adds the consistency report for the caller's organization (1.4.0). |
| `GET` | `/admin/graph/migrate` | List applied schema migrations. |
| `POST` | `/admin/graph/migrate` | Apply pending migrations. |

#### Entity management

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/admin/graph/entities` | List entities with optional `entity_type`, `workspace_id` filters. |
| `GET` | `/admin/graph/entities/{entity_id}` | Fetch single entity. |
| `DELETE` | `/admin/graph/entities/{entity_id}` | Delete entity and its aliases. |
| `GET` | `/admin/graph/entities/{entity_id}/aliases` | List source mentions for an entity. |
| `GET` | `/admin/graph/entities/{entity_id}/citations` | Citation-ready provenance for the entity. |
| `GET` | `/admin/graph/observability` | Graph extraction health, quality metrics, latency, and alert thresholds. |

#### Provenance and evidence

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/admin/graph/evidence` | Manually create an evidence link (Entity ← Chunk). |
| `GET` | `/admin/graph/documents/{document_id}/provenance` | All evidence derived from a document. |

#### Relationships

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/admin/graph/relations` | List relations. Filters: `status`, `rel_type`, `min_confidence`. |
| `POST` | `/admin/graph/relations` | Create an evidence-backed relation. |
| `GET` | `/admin/graph/relations/{relation_id}` | Fetch single relation. |
| `PATCH` | `/admin/graph/relations/{relation_id}/status` | Transition to `verified`, `rejected`, or `low_confidence`. |
| `DELETE` | `/admin/graph/relations/{relation_id}` | Delete by stable relation ID. |

#### Entity resolution

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/admin/graph/entity-resolution/candidates` | List resolution candidates for a normalised name. |
| `POST` | `/admin/graph/entity-resolution/merge` | Record a manual merge decision. |
| `POST` | `/admin/graph/entity-resolution/split` | Record a manual split decision. |

---

### Document relation API (R14-08)

`GET /documents/{id}/relations`, `.../relations/graph` and `GET /documents/relations/path`
wrap the R14-07 reads (`application/graph/document_relation_api.py`). The readable set passed
to the traversal is every non-deleted document of the organization the caller may view under the
policy engine (`readable_document_ids`; owners and admins pass `None`, which means the whole
organization), capped at `GRAPH_RELATION_READABLE_MAX_DOCUMENTS` (5000, lowest ids first; the
anchor document is always included). Documents past the cap are left out, which can only hide
results, never reveal them. Related-document pages are cut from one read of `offset + limit + 1`
rows, so the reachable depth is `GRAPH_RELATION_QUERY_MAX_LIMIT`. File names are joined from
Postgres in the caller's organization; graph documents without a live Postgres row are dropped.

`GET /admin/graph/relations/status` counts relations per type with one organization-bound read
(`document_relation_stats.py`; each relation is stored once, from its start node, and
`max(updated_at)` is the last change) and indexed documents per
`documents.graph_relations_status` from Postgres. `POST /admin/graph/relations/backfill` writes
an outbox row for task `documents.graph_relations_backfill`
(`application/graph/relation_backfill.py`): each batch queues debounced syncs for the next
`GRAPH_BACKFILL_BATCH_SIZE` indexed documents (keyset on the document id) and chains the next
batch through the outbox after `GRAPH_BACKFILL_DELAY_SECONDS`. Retried rows and batches add no
duplicates. Not run against a live Neo4j (the count query is checked with a stub).

Per-job progress (R14-10, `application/graph/relation_backfill_progress.py`): the endpoint, after its commit,
counts the organization's indexed documents and every batch adds (after its own commit, so a retried batch is not counted twice) its documents to one small
JSON value per organization in the state Redis (key `...:graph_backfill:{organization}:progress`,
expiry `GRAPH_BACKFILL_PROGRESS_TTL_SECONDS`, default 7 days). Only the latest job is tracked: a
batch of an older job, or of a job whose value expired, writes nothing. Documents queued is
documents whose sync was requested, not synced; the status page's `documents` counts show the
syncs landing. A `running` value can be stale if the graph is switched off mid-job (it expires with the TTL). The backfill doubles as the repair for documents extracted before the R14-01
order fix and for stale `CHILD_OF`, `IN_COLLECTION` and `HAS_TOPIC` edges, because every sync is
a diff against Postgres. A full re-derivation of similarity vectors still needs a reindex.
Starting a second job while one runs queues a second chain (harmless: syncs deduplicate per
window and write only differences).

#### Observability of the relation graph (R14-10)

| Series | Labels | Meaning |
|---|---|---|
| `rudix_graph_relation_sync_seconds` | `outcome` (completed, partial, failed) | Duration of one document sync (builders, graph read, delta writes); skipped syncs (graph off) are not recorded |
| `rudix_graph_relation_syncs_total` | `outcome` | Syncs by outcome |
| `rudix_graph_relations_total` | `type`, `change` (created, updated) | Relations written, counted per committed batch |
| `rudix_graph_relations_deleted_total` | `type` | Relations deleted |
| `rudix_graph_query_seconds` | `query`, `outcome` (ok, failed) | Duration of each relation read (`related_documents`, `relation_path`, `neighbourhood_*`, status counts excluded) |
| `rudix_cache_hits_total` / `rudix_cache_misses_total` | `namespace="graph_related_documents"` | Cache hit rate of the related-documents read: `hits / (hits + misses)` |

Labels are fixed vocabularies (relation types, query names, outcomes), never organization or
document identifiers. Alerts (`infra/observability/prometheus/rules/graph.yml`):
`RudixGraphRelationQueryLatencyHigh` (p95 of successful reads above 2 s, the F291 default of
`GRAPH_ALERT_QUERY_LATENCY_MS_MAX`; the rule holds the number, change both together),
`RudixGraphRelationQueriesFailing` (more than 10 percent of reads fail) and
`RudixGraphRelationSyncFailures` (more than 20 percent of syncs failed or partial). Runbook: a
latency alert usually means a hub document (check `relation_count` and the per-builder cap), a
cold cache after a version bump storm, or Neo4j memory pressure; sync failures are repaired by
the `documents.graph_relations_repair` beat task, or by a backfill. The p95 targets of the
plan (150 ms warm, 500 ms cold) stay targets until measured on the load fixture against a live
Neo4j.

### Use in retrieval, agents and the UI (R14-09)

- **Chat relation context** (default; `application/chat/pipeline/stages/_relation_context.py`,
  planner `domains/chat/services/relation_context.py`): the current version instead of the
  replaced one, no repeated copies, and the amendment, attachment or linked file a question
  needs, within the tokens that ranking selected. See docs/03. The expansion below replaces it
  in a run whose RAG profile turns it on.
- **Chat expansion** (`application/chat/pipeline/stages/_related_expansion.py`, planner
  `domains/chat/services/related_document_expansion.py`): runs in the rerank stage after the
  not-found decision when graph retrieval is on for the run and the RAG profile sets
  `graph_document_expansion`. It calls `DocumentRelationReadService.related_documents` for the
  top seed documents with the run's readable scope (`None` for an organization-wide scope), so
  it goes through the same permission predicate and cache as the API. Relations are ranked:
  the successor of a seed (an incoming `SUPERSEDES` or `VERSION_OF`), then `SUPERSEDES`,
  `VERSION_OF`, `REFERENCES`, then the other types, then by score. Chunks come from the run's
  retrieved candidates or a keyword search filtered to the related document, then pass the
  active-index, cite-access, freshness and injection checks. A seed with a successor in the
  context is moved behind it. See docs/03 for settings and limits; the trust metadata records
  `related_sources` (docs/07). Graph unavailable or a failure gives `unavailable=true` and the
  unexpanded context (log event `query.related_expansion.failed`, exception class only).
- **Agent and MCP tools** `get_related_documents` and `explain_relation`
  (`domains/agents/services/document_relation_tools.py`) wrap `DocumentRelationApiService`
  (`related`, `path`); docs/13.
- **Document page**: the "Related documents" tab reads `GET /documents/{id}/relations` and
  `.../relations/graph` (`frontend/src/components/documents/detail/DocumentRelationsTab.tsx`).
  It does not reuse the entity explorer components: they render entities, not documents, so a
  small document graph (`RelationGraphView.tsx`) was added instead.
- Open: the explorer entity routes (`search_entities`, neighbours, evidence) still do not
  receive the caller's readable set (follow-up from R14-07/R14-08).

## 11. Deployment

### Quick start

```bash
# 1. Start Neo4j
make up-graph          # starts the enterprise-graph Docker Compose profile

# 2. Enable in .env
ENTERPRISE_GRAPH_ENABLED=true
FEATURE_ENABLE_ENTITY_EXTRACTION=true
NEO4J_URI=bolt://localhost:7687
NEO4J_PASSWORD=<your-password>

# 3. Restart API and workers
make restart-api
make restart-worker
```

In development the API runs the graph migrations at startup; in staging/production run `make migrate-graph` (or let the deploy migrate step do it) before restarting. Re-index a document to populate the graph:

```bash
curl -X POST http://localhost:8000/api/v1/documents/<doc-id>/graph/reindex \
  -H "Authorization: Bearer <token>"
```

### Neo4j Edition

The default image (`neo4j:5-community`) does not support `NODE KEY` constraints. Rudix stays on Community (decision D9, 1.4.0): every write MERGEs on the node key, and the consistency check (section 8) reports duplicate keys and orphans. `neo4j:5-enterprise` remains an option for database-level constraint enforcement and clustering: set `NEO4J_ACCEPT_LICENSE_AGREEMENT=yes` and uncomment the relevant line in `docker-compose.yml`.

### Worker initialisation

The Neo4j driver is initialised in each Celery worker process via the `worker_process_init` signal in `app/workers/celery_app.py`. This is required because workers are separate OS processes and do not inherit the driver instance created by the FastAPI lifespan.

If you observe `graph_extraction_status = completed` but 0 nodes/relationships in Neo4j, verify that workers were started after the `init_neo4j()` call was added to `_initialize_worker`.

### Memory sizing

Recommended minimums for production with a medium corpus:

| Resource | Minimum | Notes |
|----------|---------|-------|
| Heap | 2 G | `NEO4J_HEAP_MAX=2G` |
| Page cache | 2 G | `NEO4J_PAGECACHE=2G` |
| Container | 6 G | `NEO4J_MEMORY_LIMIT=6g` |

Use the [Neo4j memory calculator](https://neo4j.com/developer/guide-performance-tuning/) to tune for your dataset size.

---

## 12. Troubleshooting

### Graph shows 0 nodes after indexing

**Symptom**: Document shows `graph_extraction_status = completed` but `MATCH (n) RETURN count(n)` in Neo4j Browser returns 0.

**Cause**: The Celery worker never initialised the Neo4j driver. `get_driver()` returned `None` and all writes silently no-oped.

**Fix**: Ensure `app/workers/celery_app.py` calls `run_async(init_neo4j())` inside `_initialize_worker`. Restart workers, then re-index the document (`POST /documents/{id}/graph/reindex`).

---

### `graph_extraction_status = skipped`

Both `ENTERPRISE_GRAPH_ENABLED=true` and `FEATURE_ENABLE_ENTITY_EXTRACTION=true` must be set. If either is `false`, graph extraction is skipped silently.

---

### `graph_extraction_status = failed`

Look up the `graph_extraction_run_id` from the document and search worker logs:

```
log.event = "graph.entity.upsert_error"   → Neo4j write failed
log.event = "entity_extraction.llm_error" → LLM call failed
log.event = "entity_extraction.timeout"   → LLM call timed out
```

Common causes:

| Error | Likely cause |
|-------|-------------|
| `ServiceUnavailable` | Neo4j is down or the bolt URI is wrong |
| `AuthError` | Wrong `NEO4J_USERNAME` / `NEO4J_PASSWORD` |
| `TimeoutError` on LLM call | Increase `ENTITY_EXTRACTION_TIMEOUT_SECONDS` |
| `schema_validation_error` | LLM returned malformed JSON; increase `ENTITY_EXTRACTION_MAX_RETRIES` |

---

### Migration fails on Community Edition

```
Neo4j.ClientError.Schema.EquivalentSchemaRuleAlreadyExists  - or -
Neo4j.ClientError.Statement.NotImplemented: NODE KEY is an enterprise feature
```

Switch to `NEO4J_IMAGE=neo4j:5-enterprise` or accept that uniqueness constraints won't be enforced (the graph still works).

---

### Entity resolution merging too aggressively / not enough

Tune the thresholds:

```
# Raise auto-merge threshold (be more conservative):
ENTITY_RESOLUTION_AUTO_MERGE_THRESHOLD=0.95

# Lower review threshold (catch more potential duplicates):
ENTITY_RESOLUTION_REVIEW_THRESHOLD=0.55
```

Use `GET /admin/graph/entity-resolution/candidates?normalized_name=<name>` to inspect scored candidates before changing thresholds.

---

### Relations show `status = low_confidence`

Relations below `RELATION_CONFIDENCE_THRESHOLD` (default 0.5) are stored but excluded from GraphRAG by default. To include them, lower the threshold:

```
RELATION_CONFIDENCE_THRESHOLD=0.3
```

Or promote individual relations via `PATCH /admin/graph/relations/{id}/status` with `{"status": "verified"}`.
