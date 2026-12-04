# 1.4.0 defaults and rollout record

Status: the document relationship graph is part of the optional Neo4j layer.
`ENTERPRISE_GRAPH_ENABLED` stays `false`, so a deployment that does not use the graph
behaves as in 1.3.0 (no relation is written or read, and the relation routes and agent tools
report the graph as unavailable). The changes that are active without the graph are
additive: `documents.graph_relations_status` (migration `20261204_0001`),
`documents.reference_links`, filled at extraction, and the table `document_references`
(migration `20261204_0002`, strict RLS). The ingestion chain carries a `graph_relations` stage
that skips when the graph is off. Nothing in this record was measured on a stack with a live
Neo4j, a real model, or Qdrant populated with production data (see "Not yet verified").

## Switches

| Setting | Package | Default | Meaning |
|---|---|---|---|
| `ENTERPRISE_GRAPH_ENABLED` | existing | `false` | Master switch of every graph feature below. |
| `GRAPH_RELATIONS_DEBOUNCE_SECONDS`, `GRAPH_RELATIONS_EVENT_MAX_DOCUMENTS` | R14-03 | `300`, `200` | Event-driven relation sync: at most one per document per interval. |
| `GRAPH_REFERENCES_ENABLED` | R14-05 | `true` | `REFERENCES` edges from links, identifiers and titles (CPU only). |
| `GRAPH_REFERENCE_UTILITY_RESOLUTION` | R14-05 | `false` | Optional utility-model pass over ambiguous matches. |
| `GRAPH_SIMILARITY_ENABLED` | R14-06 | `true` | `SIMILAR_TO` and `SHARES_ENTITY` from one mean vector per document (Qdrant collection `GRAPH_DOCUMENT_VECTORS_COLLECTION`). |
| `GRAPH_EXTRACTION_MODEL_PROFILE` | R14-04 | `default` | `utility` runs extraction on the organization's helper model. |
| `GRAPH_RELATION_MIN_CONFIDENCE` | R14-07 | `0.5` | Relations below it are not traversed. |
| `GRAPH_RELATION_CACHE_TTL_SECONDS` | R14-07 | `300` | Cache of related-document reads (`0` is off). |
| `GRAPH_ENTITY_LOOKUP_MODE` | R14-07 | `fulltext` | GraphRAG seed lookup; `contains` restores the earlier scan. Falls back to `contains` on its own when the index query fails. |
| `GRAPH_RETRIEVAL_CONCURRENT` | R14-07 | `true` | Graph branch of retrieval on its own session, concurrent with vector search. |
| `GRAPH_RELATION_READABLE_MAX_DOCUMENTS` | R14-08 | `5000` | Readable documents passed to a traversal for a non-admin caller. |
| `GRAPH_BACKFILL_BATCH_SIZE`, `GRAPH_BACKFILL_DELAY_SECONDS` | R14-08 | `100`, `10` | Backfill rate. |
| `graph_document_expansion` (RAG profile) | R14-09 | off | Adds chunks of related documents after rerank. Also needs `FEATURE_ENABLE_GRAPH_RAG`. |

Tuning settings (utility-resolution call and timeout limits, backfill progress TTL, expansion
seed, relation and chunk counts, the related-expansion stage budget, and the expansion chunk
and token profile fields) are not switches. They are listed in docs/21 section 2 and
`.env.example`.

The expansion stays off: its default would change only if accuracy holds on a paired run, and
no live model and populated graph were available (decision in docs/12).

## Rollout procedure

1. Deploy with `ENTERPRISE_GRAPH_ENABLED=false`. Run migrations (additive: the
   `graph_relations_status` and `reference_links` columns and the `document_references` table; full 1.4.0 rollback
   `alembic downgrade 20261203_0005`; `alembic downgrade 20261204_0001` is the partial step that
   only removes the references table and its column and keeps `graph_relations_status`).
2. On staging, start the graph (`make up-graph`), set `ENTERPRISE_GRAPH_ENABLED=true`, and
   run the graph migration runner (it applies `0005`; repeatable, `IF NOT EXISTS`).
3. Backfill existing documents with `POST /admin/graph/relations/backfill` (an owner or admin;
   resumable, rate limited). Watch `GET /admin/graph/relations/status`: `documents` counts
   and the `backfill` progress object. Re-extract documents extracted before 1.4.0 to get
   their missing `MENTIONS` edges (the backfill does not rerun extraction).
4. Run the consistency check (`include_consistency=true` on the graph health endpoint, or
   `backend/scripts/check_graph_consistency.py`). Duplicate keys, orphans and
   `cross_organization_edges` must be zero.
5. Watch `rudix_graph_relation_sync_seconds`, `rudix_graph_relation_syncs_total`,
   `rudix_graph_query_seconds` and the alerts in
   `infra/observability/prometheus/rules/graph.yml`; then enable in production.
6. Leave `graph_document_expansion` off until a paired evaluation justifies it.

Rollback: set `ENTERPRISE_GRAPH_ENABLED=false`. Graph data stays and is not read. To drop it,
delete the relation edges and the `0005` indexes by name and the
`__GraphMigration {version: "0005"}` node. No Postgres data depends on the graph.

## Exit criteria status

| Criterion | Status |
|---|---|
| Metadata relations exist after upload without a model call | Covered by builder and pipeline tests; not run against a live Neo4j |
| `GET /documents/{id}/relations` one-hop, index-backed, p95 under 150 ms warm / 500 ms cold | Not measured: no `PROFILE` plan or latency figure was captured |
| No unreadable document, relation or entity name in any response | Regression tests present (in-memory graph fake mirroring the predicates) |
| Delete and re-ingest leave no orphans or duplicates | Deletion and consistency check tested with fakes; not run live |
| Backfill completes and is resumable | Tested (cursor, idempotency, progress); not run at scale |

## Not yet verified

These need one pass on a stack with Docker (`make up-graph`), which was not available:

- The `0005` Cypher (multi-label full-text index, relationship-property indexes,
  `SUPERSEDES` reuse) and the consistency queries (`EXISTS` subqueries, `CALL { UNION }`)
  against a live Neo4j 5 Community server.
- `PROFILE` plans and warm/cold latency of the three reads (related documents, path,
  neighbourhood) on the load fixture; record them in docs/21 section 5.
- The deletion Cypher and the relation sync under concurrent writes (Community has no
  uniqueness constraints).
- The similarity path against a live Qdrant.

## Follow-ups

- Serialise relation syncs per organization and document pair (for example a Celery lock),
  and have the consistency check report and repair duplicate `relation_id` edges.
- Evaluation: add `expected_documents` to evaluation dataset cases, score
  `related_document_recall` in the worker, and add a `related_document_recall_min` gate field
  once a live paired run exists; then decide the expansion default.
- Resolve the readable document set in the route layer for the explorer entity routes
  (`/graph/entities...`), which still do not pass one.
- Per-job backfill progress lives in Redis for `GRAPH_BACKFILL_PROGRESS_TTL_SECONDS`; there is
  no concurrent-job guard.
- Frontend review page for `REFERENCES` candidates (the contract exists).
- `promtool test rules` unit tests for
  `infra/observability/prometheus/rules/graph.yml`.
