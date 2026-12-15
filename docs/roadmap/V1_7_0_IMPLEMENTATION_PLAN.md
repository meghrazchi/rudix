# v1.7.0 - Organization Export and Import: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Implemented on `feat/v1.7.0-org-portability` (pending merge to `develop`; full export flag and import API off by default)
- `Last Updated`: 2026-12-15
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [../07_API_DESIGN.md](../07_API_DESIGN.md),
  [../06_DATABASE_SCHEMA.md](../06_DATABASE_SCHEMA.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md)

## 1. Purpose

An organization's complete data can be exported from one Rudix instance as one archive and
imported into another instance, where it works as it did on the source: documents open,
chats and citations resolve, search returns the same chunks, settings and roles apply.
An archive written by an older release imports into every later release.

## 2. What exists today (verified on the baseline)

Workspace portability (F186) is a partial, metadata-only feature. This plan extends it and
keeps its endpoints and artifact format working.

| Fact | Where |
|---|---|
| Export is one JSON document built inside the HTTP request and stored in a JSON column | `backend/app/domains/admin/services/portability_service.py`, `workspace_portability_jobs.artifact` |
| Nine sections, capped at 10,000 rows each; format `rudix.workspace_export.v1` | same service |
| No document files, extracted text, chunks, vectors, or graph data are exported | `limitations` in the artifact |
| Import creates only collections, metadata field definitions, and evaluation datasets, in the caller's own organization | `_apply_import` |
| Requires role `owner` or `admin` | `backend/app/interfaces/http/admin_portability.py` |
| 132 tables: 102 carry `organization_id`, 30 do not (children such as `chat_messages`, `citations`, `document_pages`, and instance tables such as `billing_plans`) | ORM metadata |
| Users are instance-wide identities shared across organizations | `RLS_IDENTITY_TABLES` in `backend/app/db/rls.py` |
| Object storage is referenced from `documents.storage_object_key` and `users.avatar_url` | ORM metadata |
| One shared Qdrant collection with a tenant payload index; graph nodes keyed by `(organization_id, id)` | `backend/app/clients/qdrant_client.py`, `backend/app/domains/graph/schema.py` |
| Chunked AES-256-GCM stream encryption already exists for backups | `backend/app/ops/backup/crypto.py` |
| No platform-operator role exists; every role is organization-scoped | `backend/app/models/permissions.py` |
| `organizations` has no lifecycle state column and there is no read-only mode | `backend/app/models/organization.py` |

## 3. Decisions (recommended options; see overview section 5)

| Decision | Option taken | Fallback |
|---|---|---|
| D10 Import target | Always a new organization on the target instance; never a merge into an existing one | Merge mode as a later package |
| D11 Who can import | Instance operator through a CLI; an API for owners only when `ORG_IMPORT_API_ENABLED=true` (default false) | CLI only |
| D12 Secrets | Never exported. Keys, tokens, and connector credentials are re-issued or re-entered on the target | Encrypted transfer of connector and model credentials, owner opt-in |
| D13 Passwords and MFA | Not exported; imported users set a password through the reset email and re-enrol MFA | Export Argon2id hashes inside the encrypted archive |
| D14 Vectors | Exported; reused when the target's embedding model, size, and distance match, otherwise re-embedded from the imported chunks | Always re-embed |
| D15 Archive encryption | Required. Passphrase-derived key, existing AES-256-GCM stream format | Operator key file |
| D16 Billing | Subscription and customer records are not exported; the target assigns a plan | - |

## 4. Archive format

One file, streamed in both directions, never held in memory.

- Container: tar, then zstd or gzip, then the encrypted stream from
  `backend/app/ops/backup/crypto.py` with a new magic and a key derived from the passphrase
  with scrypt (`cryptography`, already a dependency). Compression codec is named in the
  header; gzip needs no new dependency, zstd needs approval.
- Layout:

  | Path | Content |
  |---|---|
  | `manifest.json` | Format version, source app version, Alembic head, source instance and organization IDs, export time, snapshot time, options, per-file SHA-256 and row counts, embedding model, vector size and distance, feature list |
  | `tables/<table>.ndjson` | One JSON object per row, deterministic key order, primary-key order |
  | `objects/<sha256>` | Each stored file once, addressed by content hash |
  | `vectors/<generation>.ndjson` | Point ID, vector, payload |
  | `graph/nodes.ndjson`, `graph/relationships.ndjson` | Organization-scoped nodes and edges |
  | `report.json` | Excluded tables and columns with the reason, warnings |

- `manifest.json` is written last and carries a checksum of the file list, so a truncated
  archive is detected before anything is applied.
- Values use stable encodings: UUID strings, RFC 3339 UTC timestamps, decimals as strings,
  bytes as base64, enums by value.

## 5. Compatibility rules

- `format_version` is `major.minor`. A minor bump only adds files, tables, or columns. A
  major bump is needed to remove or change meaning.
- The importer supports every format version back to `2.0` and the F186 JSON artifact
  (`rudix.workspace_export.v1`), which keeps its current limited behaviour.
- Each table file records the Alembic revision it was written at. The importer upgrades rows
  through a chain of small upcasters, one per schema change, registered next to the
  migration that made the change. A migration that alters an exported table without an
  upcaster or a "no change needed" marker fails CI.
- A missing column takes the model default. An unknown column or table from a newer minor
  version is skipped and listed in the import report.
- An archive with a higher major version, or a newer Alembic head than the target, is refused
  with a safe error naming the minimum target version. Import is forward only: upgrade the
  target first.
- One golden archive per released version is kept under `backend/tests/fixtures/archives/`
  and imported in CI by every later release.

## 6. Work packages

Merge order: R17-01 → R17-02 → R17-03 → (R17-04, R17-05, R17-06 in parallel) → R17-07 →
R17-08 → R17-09 → R17-10 → R17-11 → R17-12.

### R17-01 - Portability registry

- `backend/app/domains/portability/registry.py`: one typed entry per table.

  | Field | Values |
  |---|---|
  | `scope` | `tenant`, `tenant_child` (reached through a parent), `identity`, `instance`, `ephemeral` |
  | `policy` | `export`, `skip`, `reference_only` |
  | `parent` | For `tenant_child`: the join path to an organization-scoped parent |
  | Column rules | `export`, `redact`, `reissue`, `drop`, `remap_user`, `object_ref`, `json_refs` (paths inside a JSON column that hold IDs) |

- Initial classification:

  | Group | Tables (examples) | Handling |
  |---|---|---|
  | Tenant data | documents, pages, chunks, versions, collections, chats, messages, citations, feedback, verified answers, evaluations, profiles, policies, roles, taxonomy, connectors, agents, audit and usage history | Exported |
  | Identity | `users`, `organization_members`, MFA tables | Member profiles exported; users matched by email on the target (R17-08) |
  | Secrets | API key and token hashes, webhook secrets, SCIM token, share tokens, connector and bot credentials, model credentials (R11-02) | Row metadata exported, secret columns dropped, row imported as `needs_rotation` or `needs_reauth` |
  | Ephemeral | refresh sessions, one-time tokens, OAuth states, outbox, failed jobs, portability jobs, invitations | Skipped |
  | Instance | `billing_plans`, `connector_providers`, `role_permissions`, `feature_permissions`, `vector_index_generations`, billing customer and subscription rows | Not imported; the importer checks that referenced values exist on the target |

- CI test `backend/tests/test_portability_registry.py`: every table and every column in the
  ORM metadata is classified, every column whose name suggests a secret is `drop`, `redact`,
  or `reissue`, and every foreign key points to a table that is exported, remapped, or
  explicitly nullable on import. A new table without an entry fails the build.
- Generated reference `docs/api/PORTABILITY_COVERAGE.md` from the registry.

### R17-02 - Archive library

- `backend/app/domains/portability/archive/`: streaming writer and reader, manifest schema
  (Pydantic), checksums, encryption, codec.
- Reader treats the archive as untrusted input: size and entry-count caps from settings,
  compression-ratio limit, no absolute or parent paths, no links, strict JSON parsing, per-row
  size cap, authenticated decryption before any parsing.
- Tests: round trip, truncation, tampering, wrong passphrase, oversize entry, path traversal,
  malformed manifest; property-based tests for row encoding.

### R17-03 - Job model and storage

- Additive migration on `workspace_portability_jobs`: `kind` (`metadata_v1`, `full`),
  `stage`, `progress` (JSON, per-stage counts), `archive_object_key`, `archive_sha256`,
  `format_version`, `checkpoint` (JSON), `cancel_requested_at`, `target_organization_id`.
  Existing rows default to `metadata_v1`. Downgrade drops only the new columns.
- Additive column `organizations.lifecycle_state` (`active`, `importing`, `import_failed`,
  `read_only`), default `active` for every existing row. Login, the workspace switcher,
  schedulers, and write routes read it through one dependency; `active` behaves as today.
- Archives live in a private bucket prefix, not in the database; download is proxied by the
  backend with range support. Expiry stays configurable and a retention task deletes
  expired archives and uploads.
- New queue `portability` on the existing Celery workers; one running job per organization;
  settings for size caps, concurrency, and expiry under `backend/app/core/settings/`.

### R17-04 - Export: relational data

- Rows are read in one repeatable-read, read-only transaction with the tenant bound, in
  keyset-paginated batches, from the read replica when one is configured. Snapshot time goes
  into the manifest.
- Children without `organization_id` are selected through their registry join path, never by
  a client-supplied ID list.
- No row caps in `full` mode. Optional filters (date range for chat, usage, and audit
  history; exclude evaluation results) are recorded in the manifest so the importer knows the
  archive is partial.

### R17-05 - Export: files, vectors, graph

- Files: every `documents.storage_object_key` and member avatar is streamed from object
  storage, hashed, and stored once. A missing or mismatching object is a reported warning,
  not a silent gap; `--strict` turns it into a failure.
- Vectors: Qdrant scroll with the organization filter over the active generation; point
  count is compared with `document_chunks` and the difference reported.
- Graph: organization-scoped nodes and relationships with all properties, including the
  document relation edges from R14-02 when present.
- Files, vectors, and graph are read after the database snapshot; anything changed after the
  snapshot time is listed in `report.json`. A "freeze" option sets the organization to
  `read_only` (R17-03) for the export, for migrations that must be exact.

### R17-06 - Import: validation and dry run

- Stages: upload (resumable, chunked) → decrypt and verify checksums → validate → plan →
  report. Nothing is written to tenant tables in this stage.
- Checks: format and schema version, registry coverage, foreign keys resolve inside the
  archive, referenced instance values exist (plan features, connector providers, permission
  names, model names), quota and plan limits on the target, embedding compatibility, ID
  collisions with the target, slug and domain conflicts, malware scan of every file
  (existing ClamAV path), declared against actual row counts.
- The report states what will be created, skipped, re-issued, and re-embedded, and every
  action the owner must take afterwards.

### R17-07 - Import: apply

- Creates a new organization with `lifecycle_state = importing` (R17-03), invisible to logins and background
  schedulers until activation.
- `organization_id` is always the target's; the value in the archive is never trusted. The
  worker binds the tenant for RLS and every insert passes the existing `WITH CHECK` policy.
- Tables load in foreign-key order computed from the registry; self-references and cycles in
  two passes. Batched upserts keyed on primary key make every batch safe to retry; the
  checkpoint records the last table and key.
- IDs are preserved when none collide with the target, which keeps IDs embedded in JSON
  columns, Qdrant, and Neo4j valid. On collision the job uses remap mode: deterministic
  UUIDv5 from the new organization ID and the old ID, applied to key columns and to the
  `json_refs` paths declared in the registry.
- Files are written under the target organization's prefix and keys rewritten. Vectors are
  upserted into the target's active generation, or documents are queued for re-embedding
  through the normal ingestion stages (D14). Graph data is merged with the existing
  constraints.
- Imported rows fire no webhooks, emails, notifications, or usage billing. History tables
  (audit, usage) keep their original timestamps and are marked as imported.
- Activation runs verification first: row counts per table, file checksums, vector count,
  graph count, a sample of citations resolving to chunks. Failure leaves the organization in
  `import_failed`; rollback is the existing organization deletion lifecycle (F143).

### R17-08 - Identity mapping

- Members are matched to existing users on the target by normalized email; unmatched users
  are created with `password_state = unset` and no MFA, and receive the set-password email
  when the operator chooses to send it.
- A mapping file can be supplied to remap or drop members. Rows owned by a dropped member are
  reassigned to a named owner, never left dangling.
- SSO and SCIM configuration is imported disabled; domain verification must be repeated on
  the target.
- No existing user on the target gains a role they did not have, except membership of the
  imported organization as listed in the report.

### R17-09 - Access, API, and CLI

- Permissions `organization_data:export` (owner only by default) and
  `organization_data:import`; custom roles cannot be granted them; service accounts and API
  keys are refused. Export requires a fresh re-authentication (password or MFA) and is
  rate-limited.
- API, additive under `/admin/portability`: `POST /exports` gains `kind: "full"`; `POST
  /imports/uploads` (resumable), `POST /imports/{id}/validate`, `POST /imports/{id}/apply`,
  `POST /jobs/{id}/cancel`. Existing request and response shapes are unchanged.
- CLI for operators: `backend/scripts/org_export.py` and `backend/scripts/org_import.py`
  (validate, apply, resume, rollback), usable when the API is disabled and for instances
  that are not reachable from each other.
- Audit events for request, download, validate, apply, cancel, and failure, with actor,
  sizes, counts, and archive checksum; no content.

### R17-10 - Frontend

- Extend `AdminWorkspacePortabilityPage`: full export with options and passphrase, progress
  by stage, download, expiry; import wizard (upload, validation report, required follow-up
  actions, apply, result). Loading, empty, error, forbidden, and rate-limit states; four
  locales.
- Post-import checklist for the owner: rotate API keys, reconnect connectors, re-enter model
  keys, re-verify domains, re-enable SSO.

### R17-11 - Tests

- Round trip: seed an organization that touches every exported table, export, import into
  an empty database, export again, and compare the two archives after normalization.
- Cross-version: CI imports each golden archive; a job exports with the previous release
  image and imports with the current one.
- Isolation (marker `isolation`): an export never contains another organization's rows,
  files, vectors, or graph nodes; an import cannot write outside its target; an archive with
  forged `organization_id` values lands only in the target.
- Secrets: a seeded organization with every secret type exports with none of the seeded
  values present anywhere in the archive.
- Failure: kill and resume at every stage; cancel; rollback leaves no rows, files, vectors,
  or nodes.
- Scale: export and import of a large seeded organization within a fixed memory limit;
  duration recorded as the baseline.

### R17-12 - Documentation and rollout

- New document under `docs/` (format specification, compatibility policy, operator runbook,
  what is not transferred), added to `docs/README.md`; updates to `docs/07_API_DESIGN.md`,
  `docs/06_DATABASE_SCHEMA.md`, `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`,
  `backend/README.md`, `frontend/README.md`, `docs/CHANGELOG.md`.
- Flag `organization_full_export` (F159 precedence), default off; import API off by default.
- Metrics: job counts by outcome, duration per stage, bytes, rows; alert on failed jobs.

## 7. What is not transferred

Stated in the archive report and in the UI before export.

- Secrets and credentials of any kind, passwords, MFA factors, sessions.
- Billing subscription state, instance configuration, feature flags set by environment.
- Caches, queues, traces in external systems (Langfuse), metrics.
- Other organizations' data, including users' memberships elsewhere.

## 8. Exit criteria

- The registry test passes with every table and column classified.
- Round trip produces identical normalized archives; citations in imported chats resolve.
- Golden archives from every released format version import.
- Isolation and secret-absence tests pass.
- An interrupted import resumes; a failed import rolls back completely.
- F186 endpoints and the `v1` artifact behave as before.
- Coverage gates hold; security checklist updated.

## 9. Risks

| Risk | Mitigation |
|---|---|
| A new table is added and silently not exported | Registry test fails the build |
| Schema changes break old archives | Upcaster per migration, golden archives in CI |
| IDs embedded in JSON columns break after remapping | Preserve IDs by default; `json_refs` declared and tested for remap mode |
| Archive leaks personal data or secrets | Mandatory encryption, owner-only permission, re-authentication, secret-absence test, audit, expiry |
| Malicious archive | Untrusted-input reader, authenticated decryption first, malware scan, target-only writes under RLS |
| Embedding model differs on the target | Compatibility check and re-embedding path |
| Long export holds a database snapshot open | Read replica, batch limits, optional freeze, snapshot age metric |
| Half-imported organization becomes visible | `importing` state until verification passes |

## 10. Implementation notes

What was built, per package. Format, runbook, and troubleshooting are in
[../38_ORGANIZATION_EXPORT_IMPORT.md](../38_ORGANIZATION_EXPORT_IMPORT.md).

| Package | Built |
|---|---|
| R17-01 | Table registry (`app/domains/portability/registry/`): scope, policy, per-column rules (`export`, `drop`, `reissue`, `redact`, `remap_user`, `object_ref`, `json_refs`), membership paths for identity rows, forced status values for secret-bearing rows, load order with deferred foreign keys; CI tests for full coverage |
| R17-02 | Archive library (`app/domains/portability/archive/`): encrypted stream (magic `RUDIXOA1`, scrypt), gzip, safe tar writer and reader with caps, manifest and report schemas, stable row encoding |
| R17-03 | Job columns on `workspace_portability_jobs` (migration `20261215_0001`; `20261215_0002` adds the import `plan` column), organization lifecycle state (`active`, `read_only`, `importing`, `import_failed`), job guard, archive storage under a private prefix, retention task, `portability` queue |
| R17-04 | Relational export: one REPEATABLE READ snapshot, keyset batches in registry order, progress, cancellation, passphrase envelope, `ExportOptions` |
| R17-05 | Export of stored files (once per content hash), object reference table, vectors, graph, `report.json` with rows changed after the snapshot |
| R17-06 | Resumable upload, validation job and report (`ImportValidationReport`), compatibility checks, upcasters, planner, malware scan, owner and operator report views |
| R17-07 | Apply: new organization, idempotent batches with checkpoint, resume, verification, activation, follow-ups, rollback |
| R17-08 | Identity mapping: match by email, mapping file, owner and operator audiences, `allow_existing`, owner assignment |
| R17-09 | Owner-only permissions, API routes, re-authentication, rate limits, audit actions, CLI scripts `org_export.py` and `org_import.py` |
| R17-10 | Full export section and import wizard on the existing portability admin page |
| R17-11 | Round trip, isolation, secret-absence, and failure tests over a generic seeder |
| R17-12 | This document, doc updates, metrics `rudix_portability_*`, alert `RudixPortabilityJobsFailing`, `.env.example` completeness |

Decisions taken during implementation:

- Compression is gzip only (standard library); no zstd and no other new dependency. The codec
  is named in the stream header, so another codec can be added later.
- `hypothesis` is not installed; property-style tests are parametrized over seeded
  `random.Random` inputs.
- Two audiences. The operator (CLI) is trusted: members matching existing users are enrolled,
  reports are complete, an owner must remain (`--owner` names one). The owner (API) enrols an
  existing platform user only when listed in `allow_existing` and never as owner, sees a
  redacted report, and becomes the owner of the new organization.
- A partial archive cannot leave dangling references: a row whose parent row is missing from
  a present table is a validation error.
- A document whose stored file is unavailable, including external `http`, `https`, and `data`
  keys, is imported as status `failed` with a safe message; external keys are not preserved.
- A cancelled job is status `failed` with stage `cancelled`.
- `workspace_portability_jobs.artifact_size_bytes` is a 32-bit integer; an archive of 2 GiB
  or more stores NULL there and reports its size from the object.
- The browser download of an archive is held in memory; the CLI or a Range client is the way
  to fetch archives of several GiB.
- MCP has no write path for portability, so there is no lifecycle gate for it.
- Metrics are recorded in the process that runs the job; CLI runs are not scraped.

Deferred:

- A CI job that exports with the previous release image and imports with the current one.
  The in-repo half exists: the golden archive `backend/tests/fixtures/archives/v1.7.0.rxa`
  is imported by `test_portability_golden_r1711.py` on every run.
- Playwright end-to-end tests of the export and import UI.
- Verification against real PostgreSQL, Qdrant, Neo4j, and MinIO (the tests use fakes and
  SQLite); a large-organization soak.
- A dedicated portability worker pool (jobs share the ingest pool today).
- `BigInteger` for `artifact_size_bytes` (needs a migration).
