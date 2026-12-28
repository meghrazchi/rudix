# 38 - Organization Export and Import

Rudix 1.7.0 can write one organization's data to a single encrypted archive and create a
new organization from that archive on the same or another instance. This document is the
format specification, the compatibility policy, and the operator runbook. The older
metadata-only workspace export (F186, `rudix.workspace_export.v1`) keeps working and is
described in `docs/07_API_DESIGN.md` ("Workspace Portability").

Implementation plan and decisions: `docs/roadmap/V1_7_0_IMPLEMENTATION_PLAN.md`.

## Summary

| Topic | Behaviour |
|---|---|
| Export | Owner API (flag `organization_full_export`, default off) or operator CLI `backend/scripts/org_export.py` |
| Import | Operator CLI `backend/scripts/org_import.py`, or owner API only when `ORG_IMPORT_API_ENABLED=true` (default false) |
| Target | Import always creates a NEW organization; it never merges into an existing one |
| Encryption | Required. AES-256-GCM chunked stream, key derived from a passphrase with scrypt |
| Compression | gzip (standard library). No other codec is supported |
| Secrets | Never exported (see "What is and is not transferred") |
| Forward only | An archive imports into the same or a newer release, never an older one |

## Archive format

### Container

An archive is a tar stream, compressed with gzip, then encrypted. The three layers are
streamed in both directions; nothing is held in memory as a whole.

Encrypted stream header (big endian), 52 bytes:

| Field | Size | Content |
|---|---|---|
| magic | 8 | `RUDIXOA1` |
| stream version | 1 | `1` |
| chunk size | 4 | Plaintext bytes per chunk |
| codec | 8 | ASCII, NUL padded; `gzip` |
| log2(scrypt N), r, p | 1 + 1 + 1 | scrypt cost, stored so old archives stay readable |
| salt | 16 | Random per archive |
| base nonce | 12 | Random per archive |

The key is `scrypt(NFKC(passphrase), salt)`. Each chunk is AES-256-GCM with a nonce built from
the base nonce and the chunk counter, and additional data that binds the header, the chunk
position, and a final flag. The file always ends with an authenticated final chunk, so a
truncation on a chunk boundary is detected. The construction is the one of the backup stream
(`backend/app/ops/backup/crypto.py`) with its own magic. The reader checks the scrypt cost in
the header against `PORTABILITY_SCRYPT_MAX_*` before deriving any key. The passphrase is
never stored, logged, or audited. A lost passphrase cannot be recovered.

Tar members are written in a fixed order with fixed metadata, so the same data produces the
same archive layout. `manifest.json` is the LAST member; a reader that does not find it, or
finds a file list that does not match, refuses the archive.

### Layout

| Path | Content |
|---|---|
| `tables/<table>.ndjson` | One JSON object per row, sorted keys, primary-key order. Every table the registry exports is written, even when empty (except evaluation result tables with `exclude_evaluation_results`) |
| `tables/portability_object_refs.ndjson` | Object reference table (below) |
| `objects/<sha256>` | Each stored file once, named by the SHA-256 of its content |
| `vectors/<label>.ndjson` | Vector points of the active index generation, label `org-gen<N>`, `platform-gen<N>`, or `legacy` |
| `graph/nodes.ndjson`, `graph/relationships.ndjson` | Organization-scoped graph (only with the graph enabled) |
| `report.json` | Exclusions, warnings, rows changed after the snapshot |
| `manifest.json` | Written last (below) |

Only these locations are accepted by a reader. Absolute paths, `..`, backslashes, control
characters and any other location are refused.

### Manifest

| Field | Meaning |
|---|---|
| `format_version` | `major.minor`, currently `2.0` |
| `source_app_version` | Rudix version that wrote the archive |
| `alembic_head` | Database schema revision of the source |
| `source_instance_id`, `source_organization_id` | Informational; never trusted for scoping |
| `exported_at`, `snapshot_at` | UTC timestamps; the database snapshot is one REPEATABLE READ read-only transaction |
| `options` | `partial`, `include_objects`, `include_vectors`, `include_graph`, `filters` (date range and scopes) |
| `embedding` | `model`, `vector_size`, `distance` of the exported vectors, when vectors are present |
| `features` | Subset of `relational`, `objects`, `vectors`, `graph` |
| `files[]` | Per member: `path`, `kind`, `sha256`, `size`, `rows`, `alembic_revision` (table files record the revision they were written at) |
| `file_list_sha256` | SHA-256 over the sorted lines `path TAB sha256 TAB size LF`; detects a truncated or edited file list |

A reader ignores manifest fields it does not know (a newer minor version may add them).

### Row encoding

Rows are JSON, one per line. Values use stable encodings: UUID as lowercase string,
timestamps as RFC 3339 UTC with microseconds and a `Z` suffix, dates and times as ISO 8601,
decimals as plain strings, bytes as base64, enums by value, non-finite floats refused.
Decoding needs the column kind (from the model), because JSON cannot tell a UUID string from
text.

Column handling is decided by the table registry
(`backend/app/domains/portability/registry/`):

| Rule | Exporter | Importer |
|---|---|---|
| export | Value as is | Value as is |
| drop | Column absent | Rebuilt (for example full-text vectors and `qdrant_point_id`) |
| reissue | Column absent | A fresh random value (for example `users.external_auth_id`) |
| redact | `[redacted]` (or `{}` for JSON) | Kept as the placeholder |
| remap_user | User id as is | Remapped through the identity mapping |
| object_ref | Storage key as is | Rewritten under the target organization's prefix |
| json_refs | JSON with ids | Ids remapped when ids are remapped |

`organization_id` is exported but never trusted: the importer sets every organization column
to the new organization. Columns that hold a nullable organization id (`users`,
`document_chunks`) are always null in the archive. Rows reference each other by primary key;
when a primary key already exists on the target the importer maps all ids to new ones
(`id_mode: remap`), otherwise it keeps them (`preserve`).

### Object reference table

`tables/portability_object_refs.ndjson` has one row per stored file reference
(`documents.storage_object_key`, `users.avatar_url`):

| Field | Meaning |
|---|---|
| `table`, `column`, `row_id` | The referencing row |
| `key` | The source object key |
| `sha256` | Content hash, null unless `status` is `stored` |
| `size`, `expected_sha256` | Size and the checksum recorded on the row, when present |
| `status` | `stored`, `missing`, `unreadable`, `unsafe_key`, `external`, `unavailable`, `skipped` |

Document keys are accepted only under `uploads/<org>/`, `connectors/<org>/`, `sample/<org>/`;
avatars only under `avatars/<user_id>/`; any other key is `unsafe_key`. A missing,
unreadable, or checksum-mismatched file is a warning in `report.json` (never the key), or a
failure of the export with the `strict` option. The importer writes the files under the
target organization's prefix. A document whose file is not in the archive, or whose key points
to an external `http`, `https`, or `data` location, is imported as status `failed` with a safe
message and counted as `documents_unavailable`; external keys are not preserved.

### Vectors

`vectors/<label>.ndjson` rows are `{id, vector, payload}`, read from the organization's active
generation (its own generation, else the platform generation, else the legacy collection). The
manifest records the embedding model, vector size, and distance. On import the vectors are
reused only when the target's embedding model, size, and distance match; otherwise the plan
says `re_embed` and the chunks are re-indexed after the import. Point ids and payload ids are
derived from the imported chunks; a vector with a payload that names another chunk is skipped.

### Graph

`graph/nodes.ndjson` rows: `{id, labels, properties}` (`id` is the Neo4j element id).
`graph/relationships.ndjson` rows: `{id, type, start, end, properties}`. Both are
organization-scoped. With the graph disabled, or no driver, the step is skipped and `report.json`
says so; an import into an instance without a graph skips graph rows and reports it.

### Report

`report.json`: `excluded` (table, optional column, reason), `warnings`, `changed_after_snapshot`
(documents created or updated after the snapshot, at most 200), `changes_truncated`. Files,
vectors, and graph are read after the database snapshot, so a document changed in between can
be in a file but not in the tables. Use the `freeze` option for a quiet source.

## What is and is not transferred

| Transferred | Not transferred |
|---|---|
| Documents, pages, chunks, versions, extracted text, stored files | Secrets and credentials of any kind: API keys and tokens, webhook secrets, SCIM token, share tokens, connector and bot credentials, model provider credentials |
| Collections, taxonomy, chats, messages, citations, feedback, verified answers | Passwords and MFA factors (imported users set a password through the reset email and enrol MFA again) |
| Evaluations, RAG profiles, policies, roles, agents, audit and usage history | Sessions, one-time tokens, OAuth states, outbox rows, failed jobs, portability jobs, invitations |
| Member profiles (matched by email on the target) | Billing subscription and customer records (the target assigns a plan) |
| Vectors (reused or re-embedded), graph | Instance configuration, feature flags set by environment, caches, queues, traces in external systems, metrics |
| Connector, webhook, API key, and service account rows, as metadata | Other organizations' data, including a member's memberships elsewhere |

Imported rows that held a secret are created inactive: API keys, service account tokens, and
model provider credentials as `revoked`; connector credentials `revoked` and not current;
webhooks and bot installations `disabled`; the owner must rotate or re-enter them. Imported
users are created with `provisioned_by=manual`. Instance tables (plans, connector providers,
role and feature permissions, vector index generations) are not imported; the validation
checks that the values the archive references exist on the target.

A partial archive (date range or `exclude_evaluation_results`) cannot leave dangling
references: validation reports a row whose parent row is missing from a present table as an
error. A parent table missing as a whole is a warning for a partial archive.

## Identity rules

Users are instance-wide identities, so import matches members by email.

| | Operator (CLI) | Owner (API) |
|---|---|---|
| Existing users that match an archive member | Enrolled | Enrolled only when listed in `allow_existing`, never with role owner (capped to admin); others are skipped and their rows are reassigned to the acting user (`invite_existing_users` follow-up, count only) |
| New organization owner | The archive member with role owner after mapping; `--owner EMAIL` names one when none remains (refused otherwise) | The acting user (the caller who created the import job) |
| Report content | Full report (matched users, collisions, domain conflicts) | Redacted: counts only, no addresses |

A mapping file changes member addresses before the import:

```json
{"members": {"old@example.com": "new@example.com", "gone@example.com": null},
 "reassign_to": "owner@example.com", "allow_existing": []}
```

A null target drops the member; their rows are reassigned to `reassign_to`, a member that
stays. The API stores the audience at apply time; the CLI always uses the operator audience.
The imported organization is created in lifecycle state `importing` and becomes `active` only
after verification; users cannot select it before.

## Compatibility policy

- `format_version` is `major.minor`. A minor bump only adds files, tables, or columns. A
  major bump is needed to remove a field or change its meaning.
- The reader accepts every `2.x`, ignores unknown manifest fields, refuses another major
  (`archive_version_unsupported`).
- Each table file records the Alembic revision it was written at. The importer upgrades rows
  through upcasters (`backend/app/domains/portability/upcasters.py`), one per schema change,
  registered next to the migration (`@upcaster(revision, table)` or
  `no_change(revision, table, note)`). A migration that alters an exported table without one
  fails CI (`backend/tests/test_portability_upcasters.py`). The baseline revision is
  `20261215_0001`: archives written before it are refused (`archive_older_than_supported`).
- A missing column takes the model default. An unknown column or table from a newer minor
  version is skipped and listed in the report (`unknown_columns_skipped`, `unknown_table`).
- An archive whose Alembic head is newer than the target is refused
  (`archive_newer_than_target`) with the Rudix version to upgrade to. Import is forward only.
- Golden archives: the plan keeps one archive per released format version under
  `backend/tests/fixtures/archives/` and imports it in every later release.
  `v1.7.0.rxa` (format 2.0) is the first; `backend/tests/test_portability_golden_r1711.py`
  validates and applies every `*.rxa` in that folder, and the folder's `README.md` explains
  how to add one per release with `backend/scripts/make_golden_archive.py`.
- The registry test (`backend/tests/test_portability_registry.py`) fails when a table or
  column is not classified, so a new table cannot silently be left out of an export.

## Operator runbook

Run the scripts inside the API container with the production environment, from
`backend/`. They use the same services as the API and workers, in the CLI process, so they
work with the API off. The CLI needs object storage and, for import, a database role that
bypasses row-level security (`DATABASE_MAINTENANCE_URL`); import validation and apply fail
with a safe message when RLS is strict and that URL is unset.

### Passphrase handling

Never put the passphrase on the command line. Choose one source:
`--passphrase-env NAME`, `--passphrase-fd FD`, `--passphrase-file PATH`, or the hidden
prompt (export asks twice). The passphrase needs at least `PORTABILITY_MIN_PASSPHRASE_LENGTH`
characters (default 12) and is limited to 4096 bytes. Store it apart from the archive. The API
export seals the passphrase in a short-lived envelope for the worker
(`PORTABILITY_PASSPHRASE_ENVELOPE_SECONDS`, default one hour) and never stores it.

### Export

```bash
python scripts/org_export.py --organization-id <uuid> --output /secure/org.rxa \
  --passphrase-env ARCHIVE_PASSPHRASE [--strict] [--freeze] [--no-objects] \
  [--no-vectors] [--no-graph] [--exclude-evaluation-results] \
  [--date-from ISO] [--date-to ISO] [--date-scope chat|usage|audit]
```

Prints JSON: `job_id`, `sha256`, `size_bytes`, `output`. The output file must not exist and is
created with mode 0600. `--strict` fails the export when a file, vector, or graph problem is
found instead of writing a warning. `--freeze` makes the organization read-only for the
duration (released at the end, also after a failure). Any date filter or
`--exclude-evaluation-results` marks the archive partial. One portability job runs per
organization at a time.

Owner export through the API: `POST /api/v1/admin/portability/exports` with
`{"kind": "full", "passphrase": "..."}`, a fresh re-authentication header, the owner role, and
the flag `organization_full_export`; download with `GET .../exports/{id}/download`. The
archive is kept for `PORTABILITY_ARCHIVE_EXPIRY_DAYS` (default 7), then purged by the
retention task. See `docs/07_API_DESIGN.md`.

### Import

An import is recorded under an existing organization (`--organization-id`), which acts as
requester; the imported organization is always new.

```bash
# 1. Upload and validate (no data is written)
python scripts/org_import.py validate --organization-id <uuid> --archive org.rxa \
  --passphrase-env ARCHIVE_PASSPHRASE
# 2. Read the report in the output (plan, errors, warnings), then apply
python scripts/org_import.py apply --organization-id <uuid> --job-id <job> \
  --passphrase-env ARCHIVE_PASSPHRASE [--mapping members.json] [--owner EMAIL] \
  [--send-set-password-emails]
# Interrupted or failed apply: continue from the checkpoint
python scripts/org_import.py resume --organization-id <uuid> --job-id <job> \
  --passphrase-env ARCHIVE_PASSPHRASE
# Failed apply you will not resume: delete the partial organization
python scripts/org_import.py rollback --organization-id <uuid> --job-id <job>
# Job state, stage, progress, and the full operator report
python scripts/org_import.py status --organization-id <uuid> --job-id <job>
```

Validation stages: `upload`, `verifying`, `validating`, `planned`; status `validated` or
`validation_failed`. Apply stages: `verifying`, `creating_organization`, `loading`,
`verifying_import`, `completed`. Apply refuses a job unless validation passed. Apply writes in
batches, commits each batch, then its checkpoint; every insert is idempotent, so `resume`
repeats at most one batch. After `loading`, the importer verifies row counts and references
and only then activates the organization. If verification fails the organization stays
`import_failed` and the job `failed`. A cancelled run is status `failed` with stage
`cancelled`. `rollback` works only while the new organization is `import_failed` and removes
its rows, files, vectors, and graph nodes. Follow-ups after a completed import (listed in the
result): set passwords or send the set-password emails, rotate re-entered credentials,
re-embed when `re_embed` was planned, invite existing users, handle unavailable documents.

### Settings and sizing

All settings are in `backend/app/core/settings/portability.py` and `.env.example`.

| Setting | Default | Purpose |
|---|---|---|
| `FEATURE_ENABLE_ORGANIZATION_FULL_EXPORT` (flag `organization_full_export`) | false | Owner full export |
| `ORG_IMPORT_API_ENABLED` | false | Owner import routes (404 when off); the CLI always works |
| `RATE_LIMIT_PORTABILITY_REQUESTS`, `RATE_LIMIT_PORTABILITY_CHUNK_REQUESTS` | 3, 600 | Per organization and window |
| `PORTABILITY_MAX_ARCHIVE_BYTES` | 50 GiB | Total uncompressed bytes of one archive |
| `PORTABILITY_MAX_ENTRIES`, `PORTABILITY_MAX_ENTRY_BYTES`, `PORTABILITY_MAX_ROW_BYTES` | 200000, 5 GiB, 8 MiB | Per archive, entry, row |
| `PORTABILITY_MAX_COMPRESSION_RATIO` | 200 | Compression bomb guard |
| `PORTABILITY_SCRYPT_N`, `_R`, `_P` and `_MAX_*` | 2^17, 8, 1 | Write cost and reader ceilings (256 MiB memory) |
| `PORTABILITY_MAX_CONCURRENT_JOBS` | 2 | Jobs at once across the instance |
| `PORTABILITY_JOB_STALE_SECONDS` | 21600 | A running job silent this long may be restarted and no longer blocks its organization |
| `PORTABILITY_ARCHIVE_EXPIRY_DAYS`, `PORTABILITY_RETENTION_*` | 7, hourly | Purge of finished archives, uploads, and stale running import jobs |
| `PORTABILITY_MAX_UPLOAD_BYTES`, `PORTABILITY_UPLOAD_MAX_CHUNK_BYTES`, `PORTABILITY_UPLOAD_MIN_PART_BYTES`, `PORTABILITY_UPLOAD_MAX_PARTS` | 50 GiB, 64 MiB, 1 MiB, 10000 | Resumable upload |
| `PORTABILITY_EXPORT_BATCH_SIZE` | 1000 | Rows per keyset batch |
| `PORTABILITY_SCAN_MAX_OBJECT_BYTES` | 256 MiB | Largest file read into memory for the malware scan; larger ones are reported unscanned |
| `PORTABILITY_PLAN_SAMPLE_SIZE` | 200 | Identity preview size in the plan |
| `CELERY_QUEUE_PORTABILITY` | `portability` | Queue consumed by the ingest worker pool |

Sizing: work happens in the worker, streaming through a temporary file, so plan disk for one
archive plus one uploaded archive per concurrent job in the worker's temporary directory, and
object storage for the archive (kept until expiry). Export and validation read the whole
organization; run large ones off peak and consider `--freeze`. The Helm ingest worker already
lists the `portability` queue; there is no dedicated portability pool yet, so a long job
shares the ingest pool. The browser download in the admin page buffers the archive in memory; use the CLI or a
Range-capable client for archives of several GiB.

### Metrics and alerts

Prometheus series (`backend/app/core/metrics_portability.py`, worker registry):
`rudix_portability_jobs_total{kind,outcome}` (kind `export`, `import_validate`,
`import_apply`; outcome `completed`, `failed`, `cancelled`),
`rudix_portability_stage_duration_seconds{kind,stage}` (stage `total` is the whole run),
`rudix_portability_bytes_total{kind}` (stored file bytes exported; archive bytes validated),
`rudix_portability_rows_total{kind}`. The alert
`RudixPortabilityJobsFailing` (`infra/observability/prometheus/rules/portability.yml`) fires
when a run ended failed in the last 30 minutes. Runs started by the CLI happen in the CLI
process and are not scraped.

### Troubleshooting

The job `error_message` is a safe text; `validation_errors` carries codes.

| Code or message | Cause and action |
|---|---|
| `archive_decrypt_failed`, "Check the passphrase" | Wrong passphrase, or the file is not an archive |
| `archive_integrity_failed` | Truncated or modified file; fetch it again and compare the checksum printed by the export |
| `archive_format_invalid`, `archive_manifest_invalid`, `archive_unknown_codec` | Not a v2 archive, damaged manifest, or an unsupported codec |
| `archive_version_unsupported` | Another format major version; use the Rudix release that wrote it |
| `archive_limit_exceeded` | A cap was hit (size, entries, row, compression ratio); raise the matching `PORTABILITY_MAX_*` after checking the source is trusted |
| `archive_unsafe_entry`, `archive_bad_path` | A member path outside the allowed layout; the archive is refused |
| `archive_newer_than_target` | Upgrade this instance to the named Rudix version, then validate again |
| `archive_older_than_supported` | Export again from an upgraded source |
| `unknown_table`, `unknown_columns_skipped`, `format_newer_minor` | Content from a newer minor version was skipped; read the report |
| `missing_required_column`, `invalid_row_value` | Damaged or hand-edited rows |
| `dangling_reference`, `unmapped_user_references` | Rows point to a missing parent or a user not in the archive; fix with a mapping or export again without the partial filter |
| `slug_conflict`, `domain_conflict` | Another organization uses the slug or domain; the plan suggests a slug, free the domain or accept the follow-up |
| `connector_provider_missing`, `unknown_permission`, `unknown_flag` | The target lacks a value the archive references; upgrade or configure the target |
| `malware_detected`, `malware_scan_failed`, `malware_scan_bypassed` | A stored file failed or skipped the scan; see the report |
| `quota_exceeded` | The target's quota is lower than the archive |
| `upload_offset_mismatch`, `upload_checksum_mismatch`, `upload_too_large`, `upload_chunk_invalid`, `upload_incomplete`, `upload_closed` | Resumable upload problems; resume at the reported offset or upload again |
| "no longer bypasses" safe message (`MESSAGE_NO_BYPASS`) | RLS is strict and `DATABASE_MAINTENANCE_URL` is unset on the worker or CLI |
| `job_already_running` | One job per organization; wait, cancel it, or wait for `PORTABILITY_JOB_STALE_SECONDS` |
| "The imported data did not pass verification" | Roll back and re-run; read the worker logs for the failing check names |
| `no_owner`, `owner_invalid` | The import needs an owner: pass `--owner EMAIL` (CLI) or start the API import as the intended owner |

## Security notes

- The archive is untrusted input: caps on bytes, entries, rows, and compression ratio apply
  while reading; paths are checked against a closed list; scrypt cost is bounded before
  derivation; errors never contain row values.
- Nothing in an archive decides tenancy. Organization ids, user ids, and storage keys are
  rewritten by the importer; keys under another organization's prefix are never read.
- Stored files are scanned for malware during validation (files above
  `PORTABILITY_SCAN_MAX_OBJECT_BYTES` are reported unscanned); retrieved text stays untrusted
  input.
- Export and import are owner-only (`organization_data:export`, `organization_data:import`;
  not grantable to custom roles, API keys, or service accounts), step-up protected for
  export, rate limited, and audited with safe metadata (`surface` api or cli, never the
  passphrase or content).
- Archives and uploads live under a private prefix of the bucket and are served only through
  the backend. Treat an archive like a database dump: it contains all of the organization's
  documents and history. Delete copies after the import.
- Importing rows that held secrets creates them inactive; no credential crosses instances.
