# 06 - Database Schema

PostgreSQL is the source of truth for application state.

Qdrant stores vector embeddings, but PostgreSQL stores document and chunk metadata.

## Migration baseline

- Alembic baseline revision: `20260507_0001` (`backend/alembic/versions/20260507_0001_initial_schema.py`); the current head is stated at the top of the generated table reference below
- SQLAlchemy async models are defined in `backend/app/models/`.
- Repositories for core CRUD flows are in `backend/app/repositories/`.
- Local commands:
  - `cd backend && make migrate`
  - `cd backend && make downgrade`
  - `cd backend && make seed-dev`

## Entity relationship diagram

```mermaid
erDiagram
    USERS ||--o{ ORGANIZATION_MEMBERS : belongs_to
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : has
    ORGANIZATIONS ||--o{ DOCUMENTS : owns
    USERS ||--o{ DOCUMENTS : uploads
    DOCUMENTS ||--o{ DOCUMENT_PAGES : has
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : has
    DOCUMENT_CHUNKS ||--o{ CITATIONS : cited_by
    USERS ||--o{ CHAT_SESSIONS : starts
    CHAT_SESSIONS ||--o{ CHAT_MESSAGES : contains
    CHAT_MESSAGES ||--o{ CITATIONS : has
    CHAT_MESSAGES ||--o{ PIPELINE_RUNS : links
    ORGANIZATIONS ||--o{ EVALUATION_SETS : owns
    EVALUATION_SETS ||--o{ EVALUATION_QUESTIONS : contains
    EVALUATION_SETS ||--o{ EVALUATION_RUNS : has
    EVALUATION_RUNS ||--o{ EVALUATION_RESULTS : produces
    EVALUATION_RUNS ||--o{ PIPELINE_RUNS : links
    DOCUMENTS ||--o{ PIPELINE_RUNS : links
    PIPELINE_RUNS ||--o{ PIPELINE_EVENTS : contains

    USERS {
        uuid id PK
        string auth_provider_user_id
        string email
        string display_name
        timestamptz created_at
    }

    ORGANIZATIONS {
        uuid id PK
        string name
        timestamptz created_at
    }

    ORGANIZATION_MEMBERS {
        uuid id PK
        uuid organization_id FK
        uuid user_id FK
        string role
        timestamptz created_at
    }

    DOCUMENTS {
        uuid id PK
        uuid organization_id FK
        uuid uploaded_by_user_id FK
        string filename
        string file_type
        string storage_bucket
        string storage_object_key
        string status
        int page_count
        string checksum
        timestamptz created_at
        timestamptz updated_at
    }

    DOCUMENT_PAGES {
        uuid id PK
        uuid document_id FK
        int page_number
        text text
        int char_count
        timestamptz created_at
    }

    DOCUMENT_CHUNKS {
        uuid id PK
        uuid document_id FK
        int page_number
        int chunk_index
        text text
        int token_count
        string qdrant_point_id
        string embedding_model
        string index_version
        timestamptz created_at
    }

    CHAT_SESSIONS {
        uuid id PK
        uuid organization_id FK
        uuid user_id FK
        string title
        timestamptz created_at
    }

    CHAT_MESSAGES {
        uuid id PK
        uuid chat_session_id FK
        string role
        text content
        float confidence_score
        int latency_ms
        string model_name
        timestamptz created_at
    }

    CITATIONS {
        uuid id PK
        uuid chat_message_id FK
        uuid document_id FK
        uuid chunk_id FK
        int page_number
        text text_snippet
        float similarity_score
        float rerank_score
        timestamptz created_at
    }

    EVALUATION_SETS {
        uuid id PK
        uuid organization_id FK
        string name
        text description
        timestamptz created_at
    }

    EVALUATION_QUESTIONS {
        uuid id PK
        uuid evaluation_set_id FK
        text question
        text expected_answer
        uuid expected_document_id
        int expected_page_number
        timestamptz created_at
    }

    EVALUATION_RUNS {
        uuid id PK
        uuid evaluation_set_id FK
        string status
        jsonb config
        timestamptz started_at
        timestamptz completed_at
    }

    EVALUATION_RESULTS {
        uuid id PK
        uuid evaluation_run_id FK
        uuid evaluation_question_id FK
        text generated_answer
        float retrieval_score
        float faithfulness_score
        float citation_accuracy_score
        float answer_relevance_score
        int latency_ms
        jsonb details
        timestamptz created_at
    }

    PIPELINE_RUNS {
        uuid id PK
        uuid organization_id FK
        string pipeline_type
        string status
        timestamptz started_at
        timestamptz completed_at
        int duration_ms
        jsonb inputs
        jsonb outputs
        jsonb config
        jsonb logs
        text error_message
        jsonb error_details
        uuid document_id FK
        uuid chat_message_id FK
        uuid evaluation_run_id FK
        timestamptz created_at
    }

    PIPELINE_EVENTS {
        uuid id PK
        uuid pipeline_run_id FK
        int sequence
        string node_name
        string status
        timestamptz started_at
        timestamptz completed_at
        int duration_ms
        jsonb inputs
        jsonb outputs
        jsonb config
        jsonb logs
        text error_message
        jsonb error_details
        timestamptz created_at
    }
```

## Main tables

### users

Stores internal user mapping.

```sql
CREATE TABLE users (
    id UUID PRIMARY KEY,
    auth_provider_user_id TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### organizations

```sql
CREATE TABLE organizations (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### organization_members

```sql
CREATE TABLE organization_members (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id UUID NOT NULL REFERENCES users(id),
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, user_id)
);
```

### documents

```sql
CREATE TABLE documents (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    uploaded_by_user_id UUID NOT NULL REFERENCES users(id),
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL CHECK (file_type IN ('pdf', 'txt', 'docx')),
    storage_bucket TEXT NOT NULL,
    storage_object_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('uploaded', 'processing', 'indexed', 'failed', 'deleting', 'deleted')
    ),
    page_count INTEGER,
    checksum TEXT,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### document_pages

```sql
CREATE TABLE document_pages (
    id UUID PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    text TEXT NOT NULL,
    char_count INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, page_number)
);
```

### document_chunks

```sql
CREATE TABLE document_chunks (
    id UUID PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    qdrant_point_id TEXT UNIQUE,
    embedding_model TEXT NOT NULL,
    index_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- 0.6.0 (R06-09, migration 20261128_0002; nullable until the operator NOT NULL step)
    organization_id UUID,           -- = documents.organization_id; no foreign key
    fts_config VARCHAR(32),         -- english | german | spanish | french | simple
    fts_vector TSVECTOR,            -- to_tsvector(fts_config, text), written by the app
    UNIQUE (document_id, chunk_index, index_version)
);
```

`text_search_vector` (F293) stays the generated English column. The chunk stage writes
`organization_id`, `fts_config` (from the document language) and `fts_vector` for new
chunks. `documents.chunks.backfill_tenant` fills older rows in primary-key batches.
`deploy/sql/document_chunks_not_null.sql` then sets `organization_id NOT NULL` through a
validated `NOT VALID` check and adds the strict tenant policy (runbook 27). Indexes:
`idx_chunks_org_document (organization_id, document_id)` and the GIN
`idx_chunks_fts_vector`, both from migration `20261128_0003`.

### document_processing_stages

Staged ingestion bookkeeping (`0.6.0`, R06-01, migration `20261128_0001`). One row per
stage of a processing run; `run_id` is the Celery task id that holds the document's
processing claim, so a retry or redelivery of the same task finds its completed stages.
`metrics` holds counts and configuration only, never document text.

```sql
CREATE TABLE document_processing_stages (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    run_id VARCHAR(255) NOT NULL,
    stage VARCHAR(32) NOT NULL,           -- extract, clean_detect, dlp, chunk, graph_extract,
                                          -- embed, index, finalize
    status VARCHAR(16) NOT NULL DEFAULT 'pending',  -- pending | running | completed | failed
    attempt INTEGER NOT NULL DEFAULT 0,
    owner_task_id VARCHAR(255),           -- lease owner
    started_at TIMESTAMPTZ,
    heartbeat_at TIMESTAMPTZ,             -- a running row older than INGEST_STAGE_LEASE_SECONDS
                                          -- may be leased by another task
    finished_at TIMESTAMPTZ,
    artifact_ref VARCHAR(512),
    metrics JSON NOT NULL DEFAULT '{}',
    error_code VARCHAR(64),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, run_id, stage)
);
CREATE INDEX idx_document_processing_stages_org_created
    ON document_processing_stages (organization_id, created_at);
```

### document_stage_artifacts

Stage output a later stage reads: extracted pages (with table blocks), cleaned pages, and
embedding batch summaries (token counts and cost, no vectors), as zlib-compressed UTF-8
JSON. One part per page or per embedding batch; a page larger than
`INGEST_ARTIFACT_MAX_PART_BYTES` is split across consecutive parts. Finalize deletes the
run's artifacts and the stage rows of older runs; document deletion deletes both tables'
rows of the document.

```sql
CREATE TABLE document_stage_artifacts (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    run_id VARCHAR(255) NOT NULL,
    stage VARCHAR(32) NOT NULL,
    part INTEGER NOT NULL,
    content BYTEA NOT NULL,
    content_bytes INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, run_id, stage, part)
);
CREATE INDEX idx_document_stage_artifacts_org_created
    ON document_stage_artifacts (organization_id, created_at);
```

Both tables are in `RLS_STRICT_TABLES_0_6_0` (strict tenant policy) and in
`deploy/sql/force_rls.sql`. Artifacts of runs that failed for good with a retryable error
are kept for the failed-job retry until `documents.stage_artifacts.purge` deletes them
(`INGEST_STAGE_ARTIFACT_TTL_HOURS`, default 72).

### outbox_messages (0.6.0, migration 20261128_0002)

Request-path Celery dispatches written in the transaction of the document change
(transactional outbox). Published after commit; `outbox.relay` publishes the rest.

```sql
CREATE TABLE outbox_messages (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_name VARCHAR(128) NOT NULL,
    queue VARCHAR(64),
    kwargs JSON NOT NULL DEFAULT '{}',          -- ids, flags, chunking profile only
    dedupe_key VARCHAR(255) UNIQUE,              -- conflicting enqueue is a no-op
    status VARCHAR(16) NOT NULL DEFAULT 'pending', -- pending | published | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    last_error VARCHAR(128),                     -- exception class name or 'cancelled'
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_outbox_messages_org_created ON outbox_messages (organization_id, created_at);
CREATE INDEX CONCURRENTLY idx_outbox_pending ON outbox_messages (status, available_at);
```

### vector_index_generations and vector_index_generation_documents (0.6.0)

Schema for zero-downtime vector index rebuilds (used by chain A). `vector_index_generations`
is global (no tenant column): `alias_name`, unique `collection_name`, `embedding_model`,
`vector_size`, `distance`, `generation` (unique with the alias), `state` (`building`,
`verifying`, `active`, `retired`, `failed`, `dropped`), `build_cursor`, point and document
counters, `error_code`, `activated_at`, `retire_after`.
`vector_index_generation_documents` (`generation_id` CASCADE, `organization_id`,
`document_id` CASCADE, `point_count`, `indexed_at`; unique `(generation_id, document_id)`)
records which documents a generation holds.

### 0.6.0 columns on existing tables (migration 20261128_0002)

All additive and nullable, or `NOT NULL DEFAULT 0`:

| Table | Columns | Used by |
|---|---|---|
| `document_chunks` | `organization_id uuid`, `fts_config varchar(32)`, `fts_vector tsvector` (PostgreSQL only); on the ORM model since B1 (`fts_vector` deferred) | B1 |
| `connector_sync_runs` | `checkpoint_cursor json`, `checkpoint_at`, `heartbeat_at`, `lease_owner varchar(255)`, `pages_committed int default 0` | D1 |
| `connector_sync_jobs` | `next_run_at timestamptz` | D1 |
| `external_items` | `last_seen_sync_run_id uuid` (no foreign key) | D1 |
| `agent_runs` | `lease_owner`, `lease_expires_at`, `request_snapshot json`, `resume_count int default 0` | C2 |

Migration `20261128_0003` builds `idx_chunks_org_document (organization_id, document_id)`,
GIN `idx_chunks_fts_vector (fts_vector)`, `idx_outbox_pending`, `idx_connector_sync_jobs_due
(status, next_run_at)`, `idx_agent_runs_lease (status, lease_expires_at)`, and the non-unique
`idx_agent_tool_calls_run_idem (agent_run_id, idempotency_key_hash)` with
`CREATE INDEX CONCURRENTLY`.

### chat_sessions

```sql
CREATE TABLE chat_sessions (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id UUID NOT NULL REFERENCES users(id),
    title TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### chat_messages

```sql
CREATE TABLE chat_messages (
    id UUID PRIMARY KEY,
    chat_session_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    confidence_score DOUBLE PRECISION,
    latency_ms INTEGER,
    model_name TEXT,
    token_input_count INTEGER,
    token_output_count INTEGER,
    cost_usd NUMERIC(12, 6),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### citations

```sql
CREATE TABLE citations (
    id UUID PRIMARY KEY,
    chat_message_id UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents(id),
    chunk_id UUID NOT NULL REFERENCES document_chunks(id),
    page_number INTEGER,
    text_snippet TEXT NOT NULL,
    similarity_score DOUBLE PRECISION,
    rerank_score DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

## Evaluation tables

### evaluation_sets

```sql
CREATE TABLE evaluation_sets (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### evaluation_questions

```sql
CREATE TABLE evaluation_questions (
    id UUID PRIMARY KEY,
    evaluation_set_id UUID NOT NULL REFERENCES evaluation_sets(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    expected_answer TEXT,
    expected_document_id UUID REFERENCES documents(id),
    expected_page_number INTEGER,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    -- 1.8.0 (R18-04), migration 20261216_0003, all nullable; see below.
);
```

1.8.0 (R18-04) adds to `evaluation_questions`: `expected_sources` (JSON list of
`{document_id, page_number, chunk_id, document_version_id}`; it keeps the document id after the
`ON DELETE SET NULL` of `expected_document_id`), `expected_behavior` (`answer`, `refuse`,
`clarify`), `required_facts` and `forbidden_content` (JSON lists), `weight` (> 0) and `split`
(`dev`, `test`), with CHECK constraints for the three bounded values. A NULL field reads as the
old behavior. Migration `20261216_0003` backfills `expected_sources` from `expected_document_id`
in batches (rerun-safe); its downgrade drops the checks and the columns (the single document and
page stay). `evaluation_dataset_versions.snapshot` now also holds the questions
(`snapshot_format` 2, no schema change). Portability: `expected_sources` and the snapshot follow
the id remap (`json_refs`), `required_facts` and `forbidden_content` are reviewed JSON, and the
revision is a registered `no_change` upcaster.

### evaluation_runs

```sql
CREATE TABLE evaluation_runs (
    id UUID PRIMARY KEY,
    evaluation_set_id UUID NOT NULL REFERENCES evaluation_sets(id),
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    config JSONB NOT NULL DEFAULT '{}',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    -- 1.8.0 (R18-01), migration 20261216_0001, all additive; see below.
);
```

1.8.0 (R18-01) adds to `evaluation_runs` (existing columns and values stay):

- `organization_id` (nullable during the expand phase, backfilled from the dataset in batches,
  strict RLS), `dataset_version_id` (the pinned dataset version), `parent_run_id` (a re-run).
- `status` also allows `cancelling` and `cancelled`. A run that finished with some errors stays
  `completed` and says so in `outcome` (`passed`, `completed_with_errors`, `failed`,
  `cancelled`, `budget_exceeded`).
- `summary` (JSON; also mirrored at `config.metrics_summary` for one release), counters
  `items_total`, `items_done`, `items_errored`, `total_input_tokens`, `total_output_tokens`,
  `total_cost_usd`, `error_code`.
- `executor`, `triggered_by` (`user`, `service_account`, `schedule`, `ci`), `idempotency_key`
  (unique per organization), `config_hash` and `fingerprint` (JSON, see
  `app/domains/evaluations/fingerprint.py`), `heartbeat_at`, `cancel_requested_at`.

### evaluation_run_items

One row per run, target, question and trial (1.8.0, R18-01). Unique on
`(evaluation_run_id, target_index, evaluation_question_id, trial)`. `question_hash` is the
SHA-256 of the question as it was when the run started. `status` is `pending`, `running`,
`scored`, `errored` or `skipped`; `attempt`, `error_code` and the timings describe the last
attempt. Strict RLS on `organization_id`.

### evaluation_results

```sql
CREATE TABLE evaluation_results (
    id UUID PRIMARY KEY,
    evaluation_run_id UUID NOT NULL REFERENCES evaluation_runs(id) ON DELETE CASCADE,
    evaluation_question_id UUID NOT NULL REFERENCES evaluation_questions(id),
    generated_answer TEXT,
    retrieval_score DOUBLE PRECISION,
    faithfulness_score DOUBLE PRECISION,
    citation_accuracy_score DOUBLE PRECISION,
    answer_relevance_score DOUBLE PRECISION,
    latency_ms INTEGER,
    details JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    -- 1.8.0 (R18-01): organization_id, run_item_id (unique), target_index, trial, tokens, cost
    -- and judge fields; see below.
);
```

1.8.0 (R18-01) adds to `evaluation_results`: `organization_id` (nullable until a later contract
migration, strict RLS), `run_item_id` (unique, so writing a result is an upsert),
`target_index`, `trial`, `input_tokens`, `output_tokens`, `cost_usd`, `judge_model`,
`judge_prompt_version` and `judge_error_code`. Migration `20261216_0001` adds the columns and
the foreign keys (`NOT VALID`) and, on PostgreSQL, `BEFORE INSERT` triggers that fill
`organization_id` when it is NULL (a rolling-deploy aid, dropped in the contract step).
`20261216_0002` backfills in committed batches, validates the keys, builds the unique
constraint and the organization index with `CREATE INDEX CONCURRENTLY`, and enables the
strict policies.

### Judge, review and reference tables (1.8.0, R18-06 and R18-07)

All strict RLS on `organization_id`; migrations `20261216_0004` and `20261216_0005` add empty
tables only.

- `evaluation_judge_cache`: one judged metric per digest of rubric, judge model, question,
  answer and context. Unique per organization; pruned after
  `EVALUATION_JUDGE_CACHE_RETENTION_DAYS`.
- `evaluation_calibration_examples`: the organization's answers with human scores.
- `evaluation_judge_calibrations`: agreement of one judge configuration with those examples.
- `evaluation_item_reviews`: a reviewer's override per run item and metric, stored beside the
  judge score.
- `evaluation_reference_runs`: at most one pinned run per dataset.

### evaluation_schedules (1.8.0, R18-11)

Migration `20261216_0006`, an empty table with strict RLS on `organization_id`: dataset, owner,
name, run configuration, cron expression and time zone, `enabled`, `next_run_at`,
`last_run_at`, `last_run_id`, `notify_run_id` (an ended run still to report),
`disabled_reason` and `last_error_code`.

### Portability (R17-01)

Every table and column above is classified in the portability registry
(`app/domains/portability/registry/entries_evaluation.py`). The judge cache, judge
calibrations and schedules do not travel: they are derived or act as a user of this
deployment.

## Automation tables

Migrations `20261228_0004` (eight empty tables with strict RLS on `organization_id`) and
`20261228_0005` (more allowed values for notices, emails, and the AI Protect surface). Feature
flag `automations`, off by default.

- `automations`: what a person turned on: recipe, settings (IDs of sources, no names), the chosen
  time, owner, `status` (`draft`, `active`, `paused` with a `pause_reason` code), `next_run_at`
  (set only while active), and `memory` (IDs, hashes, and codes a recipe keeps between runs).
- `automation_runs`: one execution. `(automation_id, tick_key)` is unique, so a planned time never
  runs twice; `lease_owner` and `lease_expires_at` decide which worker owns it. Counts, cost, and
  codes only.
- `automation_seen_documents`: document and change marker of the last successful run of a change
  list.
- `automation_results`, `automation_result_parts`, `automation_result_sources`: what a run found,
  for one person (`owner_id`). A part lists every document it was made from and their number
  (`source_count`); it is shown only while the reader may read all of them.
- `automation_result_reads`: opened, rating.
- `automation_org_settings`: switch, email permission, and budget with the amount used this month.
  Its row lock orders budget reservations and run starts of an organization.

Retention (daily, on by default): results 90 days, except the newest of an automation; runs 180
days; previews 24 hours; automations without an owner 90 days. An organization export carries
`automations` only, always paused with the reason `imported`.

## Pipeline observability tables

### pipeline_runs

```sql
CREATE TABLE pipeline_runs (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    pipeline_type TEXT NOT NULL CHECK (
        pipeline_type IN ('document.process', 'document.reindex', 'document.delete', 'chat.query', 'evaluation.run')
    ),
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER CHECK (duration_ms >= 0),
    inputs JSONB NOT NULL DEFAULT '{}',
    outputs JSONB NOT NULL DEFAULT '{}',
    config JSONB NOT NULL DEFAULT '{}',
    logs JSONB NOT NULL DEFAULT '[]',
    error_message TEXT,
    error_details JSONB NOT NULL DEFAULT '{}',
    document_id UUID REFERENCES documents(id) ON DELETE CASCADE,
    chat_message_id UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
    evaluation_run_id UUID REFERENCES evaluation_runs(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### pipeline_events

```sql
CREATE TABLE pipeline_events (
    id UUID PRIMARY KEY,
    pipeline_run_id UUID NOT NULL REFERENCES pipeline_runs(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL CHECK (sequence >= 0),
    node_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'completed', 'failed', 'skipped')),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER CHECK (duration_ms >= 0),
    inputs JSONB NOT NULL DEFAULT '{}',
    outputs JSONB NOT NULL DEFAULT '{}',
    config JSONB NOT NULL DEFAULT '{}',
    logs JSONB NOT NULL DEFAULT '[]',
    error_message TEXT,
    error_details JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (pipeline_run_id, sequence)
);
```

## Additional production tables

### usage_events

Track cost, tokens, and feature usage.

```sql
CREATE TABLE usage_events (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id UUID REFERENCES users(id),
    event_type TEXT NOT NULL,
    model_name TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd NUMERIC(12, 6),
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### audit_logs

```sql
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id UUID REFERENCES users(id),
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id UUID,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

## 0.9.0 tables

Migrations `20261129_0001` to `20261129_0003` (0.9.0, S1) add the schema the account,
MFA, and billing work packages build on. Everything is additive: new, empty tables, nullable
columns, and one `NOT NULL` column with a constant default. Nothing in the 0.9.0 foundation
reads or writes them on a request path yet; A1, A2, A3, B1, and B2 do.

| Table | Purpose | RLS class |
|---|---|---|
| `auth_one_time_tokens` | Single-use tokens: email verification, password reset, MFA challenge and enrolment, step-up, SAML request and assertion ids. Only `token_hash` (SHA-256 hex, unique) is stored; `purpose` CHECK; `user_id`, `organization_id` (both nullable, CASCADE), `session_id`, `expires_at`, `consumed_at`, `attempt_count`/`max_attempts`, `created_ip`, `metadata` (never secrets or email text). Purged daily by `auth.tokens.purge_expired` once unusable for `AUTH_ONE_TIME_TOKEN_RETENTION_HOURS` (24). | lookup (read before a tenant is bound) |
| `user_mfa_factors` | One row per MFA enrolment (`factor_type` `totp`, `status` `pending` or `active`); the secret is encrypted (`encrypted_secret`, `secret_key_id`, `secret_algorithm`); `last_used_step` blocks code reuse. Partial unique index: one `active` factor per user and type. | none (no `organization_id`; a factor protects the user everywhere) |
| `user_mfa_recovery_codes` | Keyed hashes (`code_hash`, unique) of single-use recovery codes (`used_at`), per factor. | none (no `organization_id`) |
| `org_login_policies` | One row per organisation: `mfa_required` (false), `mfa_grace_period_days` (7, CHECK 0 to 90), `mfa_required_since`, `updated_by_id`. No row keeps today's behaviour. | lookup (read at login) |
| `billing_plans` | Global plan catalogue: `plan_key` (unique), display name and order, `quota_limits` and `stage_limits` (same shapes as `org_quota_policy`), `provider_prices` (`{"stripe": {"month": "price_x"}}`), `display_prices` (`{"month": {"amount_minor": 2900, "currency": "usd"}}`). | none (no `organization_id`) |
| `billing_customers` | Provider customer per organisation (unique `organization_id`; unique `(provider, provider_customer_id)`). | lookup (webhooks) |
| `billing_subscriptions` | Provider subscription per organisation: `plan_key`, `status` CHECK (Stripe's eight states), interval and period, `cancel_at_period_end`, `grace_until`, `last_event_created_at` (older events are ignored), `last_synced_at`. Unique `(provider, provider_subscription_id)`. | lookup (webhooks) |
| `billing_invoices` | Invoices copied from provider events: number, status, currency, `amount_due_minor`/`amount_paid_minor`, hosted and PDF URLs, period, `issued_at`. Unique `(provider, provider_invoice_id)`; index `(organization_id, issued_at)`. | strict |
| `billing_webhook_events` | One row per provider event (unique `(provider, event_id)`, the deduplication key): type, `event_created_at`, `organization_id` (SET NULL), `status` CHECK (`received`, `processed`, `ignored`, `failed`), `error_code`, `payload_sha256` (never the payload). | lookup (webhooks) |

Columns on existing tables:

| Table | Column | Notes |
|---|---|---|
| `users` | `email_verified_at timestamptz` | NULL: mailbox not proven. Nothing enforces it by default. |
| `auth_refresh_sessions` | `auth_method varchar(16) NOT NULL DEFAULT 'password'` (CHECK `password`, `sso`), `mfa_verified_at timestamptz` | Constant default: metadata only on PostgreSQL 11+; the CHECK is added `NOT VALID` (enforced on every write, not validated in the migration: see below). |
| `org_quota_policy` | `stage_limits json` | NULL means every optional pipeline stage is allowed (the behaviour before 0.9.0). |
| `email_delivery_logs`, `user_notification_preferences` | `event_type` CHECK | Now the full `EmailEventType` list: adds `email_verification`, `password_reset`, and `onboarding_reminder` (in the model since F353, never migrated). Added `NOT VALID` (enforced on every write, not validated in the migration: see below). |

The RLS lists are `RLS_LOOKUP_TABLES_0_9_0` and `RLS_STRICT_TABLES_0_9_0` in
`backend/app/db/rls.py`; the migrations copy them as literals and
`tests/test_rls_coverage.py` checks both. `deploy/sql/force_rls.sql` includes the new policy
tables. Every new foreign key has an index (`tests/test_fk_index_guard.py`).

The two CHECK constraints on large existing tables (`auth_refresh_sessions.auth_method`,
`email_delivery_logs.event_type`, and the `user_notification_preferences` list with it) stay
`NOT VALID` (`pg_constraint.convalidated = false`). Alembic runs the upgrade in one
transaction, so a `VALIDATE CONSTRAINT` there would scan the table while the `ACCESS
EXCLUSIVE` lock of the `ADD COLUMN` or `ADD CONSTRAINT` is still held. No existing row can
violate them (a new column with a constant default; a widened list), and PostgreSQL enforces
a `NOT VALID` CHECK on every insert and update. A later migration may validate them inside
an autocommit block (docs/CONTRIBUTING.md, "Database migrations").

Rollback: `alembic downgrade 20261128_0003` drops the nine tables, the four columns, and the
policies, and puts back the previous `event_type` lists (`NOT VALID`, so rows with the new
event types do not block it). It loses every outstanding token, every MFA enrolment and
recovery code, every organisation login policy, all billing state (the provider keeps the
subscriptions), and every plan stage limit. Run it only before any production use of these
features. `tests/test_migrations_0_9_0_pg.py` runs upgrade, downgrade, and upgrade again.

## 1.1.0 changes

- `20261203_0001` (R11-09) adds `reauth` (password re-authentication) to
  `ck_auth_one_time_tokens_purpose_allowed` (PostgreSQL `NOT VALID` replacement); its
  downgrade deletes outstanding `reauth` tokens and restores the previous list.
- `20261203_0002` (R11-10, additive):
  - `usage_events.credential_source` (VARCHAR(16), nullable; `organization`, `platform`,
    `mixed`, or NULL for rows recorded before 1.1.0 and rows without a model call) and
    `usage_events.cached_input_tokens` (INTEGER, nullable, `>= 0`). Both CHECK constraints
    are added `NOT VALID` on PostgreSQL (every existing row is NULL, so none can violate them).
  - `org_observability_settings`: one row per organization for its own Langfuse project
    (`langfuse_host`, `encrypted_langfuse_public_key` and `encrypted_langfuse_secret_key`
    with `encryption_key_id` and `encryption_algorithm`, `public_key_last4`,
    `langfuse_redaction_mode` `none`/`inputs`/`all`, `langfuse_sample_rate` 0-1,
    `langfuse_capture_input_output`, `version`, `updated_by_id`). Strict RLS (`RLS_STRICT_TABLES_1_1_0`); `deploy/sql/force_rls.sql`
    includes it.
  - Rollback: `alembic downgrade 20261203_0001` drops the table and both columns; it loses
    every organization's Langfuse settings and the per-row credential source (cost and token
    totals stay).

## Recommended indexes

```sql
CREATE INDEX idx_documents_org_status ON documents(organization_id, status);
CREATE INDEX idx_documents_uploaded_by ON documents(uploaded_by_user_id);
CREATE INDEX idx_chunks_document_id ON document_chunks(document_id);
CREATE INDEX idx_chunks_qdrant_point_id ON document_chunks(qdrant_point_id);
CREATE INDEX idx_chat_sessions_user ON chat_sessions(user_id, created_at DESC);
CREATE INDEX idx_chat_messages_session ON chat_messages(chat_session_id, created_at);
CREATE INDEX idx_citations_message ON citations(chat_message_id);
CREATE INDEX idx_eval_runs_set ON evaluation_runs(evaluation_set_id, created_at DESC);
CREATE INDEX idx_pipeline_runs_org_created ON pipeline_runs(organization_id, created_at DESC);
CREATE INDEX idx_pipeline_events_run_sequence ON pipeline_events(pipeline_run_id, sequence);
CREATE INDEX idx_usage_org_created ON usage_events(organization_id, created_at DESC);
```

### Hot-path and foreign-key indexes (0.4.0, R04-02)

Revisions `20261127_0001`, `20261127_0002`, and `20261127_0003` add these indexes. Each one
has a matching `Index(...)` entry (same name, column order, and direction) in the model's
`__table_args__`.

```sql
-- 20261127_0001
CREATE INDEX idx_chat_sessions_org_created ON chat_sessions(organization_id, created_at DESC);
CREATE INDEX idx_chat_sessions_org_user_updated
    ON chat_sessions(organization_id, user_id, updated_at DESC, id DESC);  -- session list sort
CREATE INDEX idx_activity_timeline_events_org_created
    ON activity_timeline_events(organization_id, created_at DESC);
CREATE INDEX idx_chat_shares_org_created ON chat_shares(organization_id, created_at DESC);
CREATE INDEX idx_notifications_org_created ON notifications(organization_id, created_at DESC);
CREATE INDEX idx_citations_document ON citations(document_id);
CREATE INDEX idx_citations_chunk ON citations(chunk_id);
-- 20261127_0002
CREATE INDEX idx_documents_org_created
    ON documents(organization_id, created_at DESC, id DESC);  -- default document list sort
CREATE INDEX idx_external_items_connection ON external_items(connection_id);
CREATE INDEX idx_source_documents_document ON source_documents(document_id);
CREATE INDEX idx_evaluation_results_question ON evaluation_results(evaluation_question_id);
CREATE INDEX idx_webhook_deliveries_webhook_created
    ON webhook_deliveries(webhook_id, created_at DESC);
CREATE INDEX idx_webhook_deliveries_org_created ON webhook_deliveries(organization_id, created_at);
-- 20261127_0003
CREATE INDEX idx_organization_members_user ON organization_members(user_id);
CREATE INDEX idx_usage_events_user_created ON usage_events(user_id, created_at);
CREATE INDEX idx_audit_logs_user_created ON audit_logs(user_id, created_at);
```

Not added because an index already leads with the column: `citations(chat_message_id)`
(`idx_citations_message`) and `connector_sync_runs(connection_id)`
(`idx_connector_sync_runs_connection_status`).

**Building and rolling back.** On PostgreSQL the migrations build each index with
`CREATE INDEX CONCURRENTLY ... IF NOT EXISTS` inside an autocommit block, with
`statement_timeout = 0` and `lock_timeout = '10s'`, so reads and writes continue during the
build. A failed concurrent build leaves an `INVALID` index; rerunning the upgrade drops an
index of the same name only when `pg_index.indisvalid` is false and builds it again, and it
never rebuilds a valid index. Downgrade drops the indexes with `DROP INDEX CONCURRENTLY IF
EXISTS`. The migrations change no data, and old application code does not depend on the
indexes, so an application rollback without a schema downgrade is safe. Because the build
runs outside a transaction, run these upgrades on their own rather than with other
migrations in a single maintenance window that expects all-or-nothing behaviour.

**Foreign-key index guard.** `backend/tests/test_fk_index_guard.py` fails when a
single-column foreign key is not the leading column of a non-partial index, unique
constraint, or primary key. The foreign keys that were unindexed at 0.4.0 are listed in
`backend/tests/fixtures/fk_index_exemptions.txt`; the list may only shrink (a stale entry
also fails). A new foreign key needs an index, or an exemption line with a justification.
The SQLite test checks the model metadata; a PostgreSQL twin (`requires_postgres`) reads
`pg_constraint` and `pg_index` from the migrated schema, so drift between models and
migrations also fails. Known drift at 0.4.0 is tagged in the file: `@db-only` for
`authorization_conflicts.grant_id`, `deny_id`, and `decision_log_id` (foreign keys only in
the migrations).

**Query plans.** `backend/tests/test_query_plans_pg.py` runs `EXPLAIN (FORMAT JSON)` for ten
hot queries (document list, session list, message list, citations by message IDs,
notification list, audit and usage ranges, memberships by user, API key by hash, auth
session by ID) under `SET LOCAL enable_seqscan = off` and fails on a `Seq Scan` of the
target table. The test tables are empty, so this shows each index is usable for the query
shape, not that the planner picks it on production data.

## Row-level security

PostgreSQL row-level security is defense in depth under the application's own
`organization_id` filters (`R04-08`). Migration `20261127_0004` puts one policy,
`tenant_isolation_policy`, on the tables with an `organization_id` column (87 of 90; the
three identity tables below get none). The lists live in `backend/app/db/rls.py`;
`tests/test_rls_coverage.py` fails when a new tenant table is in no list or when the
migration's literal copy differs.

| List | Tables | Unset tenant (`app.current_organization_id` empty) | Bound tenant |
|---|---|---|---|
| `RLS_STRICT_TABLES` | 72 frozen in `RLS_STRICT_TABLES_0_4_0` plus `RLS_STRICT_TABLES_0_6_0` (`document_processing_stages`, `document_stage_artifacts`, migration `20261128_0001`; `outbox_messages`, `vector_index_generation_documents`, migration `20261128_0002`): everything not listed below | all rows, unless `app.rls_mode = 'strict'`: then no rows and no writes | own rows only |
| `RLS_LOOKUP_TABLES` | 15: `api_keys`, `service_accounts`, `service_account_tokens`, `organization_invitations`, `chat_shares`, `answer_shares`, `agent_trace_share_tokens`, `org_sso_configs`, `org_domain_verifications`, `org_scim_configs`, `bot_installations`, `bot_user_mappings`, `connector_oauth_states`, `incidents`, `incident_notes` | all rows (needed before the tenant is known: credential and token lookups, SSO/SCIM discovery, OAuth state, bot inbound, public status) | own rows only |
| `RLS_IDENTITY_TABLES` | 3: `users`, `organization_members`, `auth_refresh_sessions` | no policy, RLS stays disabled | all rows: one user spans organizations, so a request bound to organization B must still read the user (home organization A), list every membership (workspace switcher), and revoke the user's sessions in every organization (logout-all, password change) |

Both conditions apply to `USING` and `WITH CHECK`, so a bound tenant cannot insert or move
a row into another organization. The two settings are transaction-local
(`set_config(..., true)`); the application sets them in one statement per transaction
(marked `/* rudix:session-context */`). See `docs/22_AUTHORIZATION_SYSTEM.md` section 11
for the modes and the roles.

Notes:

- Policies do not apply to the table owner, to superusers, or to roles with `BYPASSRLS`.
  `FORCE ROW LEVEL SECURITY` is not used before `0.5.0`, so isolation takes effect only
  when the application connects as the non-owner `rudix_app` role
  (`deploy/sql/provision_roles.sql`).
- `chat_messages`, `citations`, and `document_pages` have no `organization_id` and are
  not covered; they are reached through covered parent rows. `document_chunks` has the
  column since `0.6.0` but no policy until the backfill and
  `deploy/sql/document_chunks_not_null.sql` (`RLS_PENDING_TABLES`).
- The policy keeps index use: under the policy the document list still uses
  `idx_documents_org_created` (`tests/test_rls_enforcement_pg.py`).
- Migration safety: `ENABLE ROW LEVEL SECURITY` and `CREATE POLICY` take a brief ACCESS
  EXCLUSIVE lock per table and rewrite nothing. The migration sets `lock_timeout = '5s'`
  and fails instead of queueing behind long transactions; run it at low traffic and rerun
  on a lock timeout. Downgrade to `20261127_0003` restores the 12-table policy of
  `20260715_0001` and disables RLS on the other tables.

## Retention and partitioning

`R04-09` adds two things: retention by batched delete for five append-only tables, and
tooling for monthly range partitions. No table was partitioned in
`0.4.0`; `ai_activity_events` (1.9.0) is, see below.

### Retention by batched delete

| Table | Setting (days, unset = keep) | Floor |
|---|---|---|
| `usage_events` | `RETENTION_USAGE_EVENTS_DAYS` | 7 |
| `audit_logs` | `RETENTION_AUDIT_LOGS_DAYS`, overridden per organisation by `organization_governance_policies.audit_log_retention_days` | 30 |
| `authorization_decision_logs` | `RETENTION_AUTHORIZATION_DECISION_LOGS_DAYS` | 7 |
| `activity_timeline_events` | `RETENTION_ACTIVITY_TIMELINE_EVENTS_DAYS` | 7 |
| `webhook_deliveries` | `RETENTION_WEBHOOK_DELIVERIES_DAYS` | 7 |

Every default is "keep". Usage events feed quotas and invoices, so set their window only
after billing exports cover the deleted period.

The beat task `maintenance.retention.purge` runs daily at 03:15 UTC on a maintenance
session (`DATABASE_MAINTENANCE_URL` when set). For each table with a window, it walks every
organisation and repeats
`DELETE FROM t WHERE id IN (SELECT id FROM t WHERE organization_id = :org AND created_at < :cutoff ORDER BY created_at LIMIT :batch)`,
committing after each batch. Each batch walks the table's `(organization_id, created_at)`
index.

- `RETENTION_DELETE_BATCH_SIZE` (default 5000, 100..50000) sets the batch size.
- `RETENTION_MAX_BATCHES_PER_RUN` (default 200) caps the non-empty batches per table per
  run. The next run continues where this one stopped.
- `RETENTION_ENABLED=false` stops every delete.

The beat task `agents.traces.purge` (daily, 03:30 UTC) uses the same three settings for agent
runs: it deletes the completed, failed, and cancelled `agent_runs` that ended more than
`agent_trace_retention_policies.retain_days` ago, with their steps, tool calls, approvals, and
share links (at most 500 runs per batch). Organisations without a stored policy keep every run,
and queued, running, or waiting runs are never deleted.

The audit window for an organisation is its override when set, and otherwise the platform
default. The override is set through `PATCH /admin/governance` (30..3650 days, `null`
clears it), and migration `20261127_0005` enforces the floor with
`ck_organization_governance_policies_audit_retention_min`. A rerun with nothing to delete
is a no-op. `authorization_conflicts.decision_log_id` references
`authorization_decision_logs` with `ON DELETE SET NULL`, so purging a decision log clears
that link and keeps the conflict.

### Partition tooling

Partitions follow these conventions:

- A partition is named `<table>_pYYYYMM` and holds `[YYYY-MM-01 00:00 UTC, next month)`.
- There is no default partition, so a row dated in a month without a partition is
  rejected.
- The helpers in `backend/app/db/partitioning.py` act only on tables listed in
  `pg_partitioned_table`.

The beat task `maintenance.partitions.ensure` runs daily at 03:45 UTC. For each retention
table that is already partitioned, it:

- creates this month's and next month's partitions;
- detaches and drops partitions whose upper bound is past the retention window, using plain
  `DETACH` and `DROP` in one short transaction with `lock_timeout` (`DETACH ... CONCURRENTLY`
  cannot run in a transaction block);
- sets `rudix_partition_missing{table}`.

For audit logs, a partition is dropped only past the longest window of any organisation,
and never while the platform default is "keep". None of these tables is partitioned today,
so the task does nothing.

### Partitioned table: `ai_activity_events` (1.9.0)

`ai_activity_events` was created partitioned by month on `occurred_at` (migration
`20261220_0002`). It does not use the tooling above:

- The primary key is `(id, occurred_at)` and the idempotency key is unique per partition only.
  The ingest checks for known keys under a row lock per organization, which makes it unique
  across partitions.
- `ai_security.partitions.ensure` (daily, 02:20 UTC) creates this month's partition and the next
  `AI_SECURITY_PARTITION_MONTHS_AHEAD` (default 2).
- A default partition, `ai_activity_events_default`, takes a row for a month without a partition,
  so an insert never fails.
- Partitions are created and dropped by two `SECURITY DEFINER` functions with a fixed
  `search_path`, which only `rudix_maintenance` may execute. A new partition gets strict RLS and
  takes over the rows of its month from the default partition.
- `organization_id` has no foreign key. With one, creating or dropping a partition would lock
  `organizations` and stop every query on it.
- Retention (`ai_security.retention.purge`, daily, 02:40 UTC) deletes expired rows in batches.
  The organization that waited longest comes first, and each gets a few batches before one gets
  more. Then it deletes the events of organizations that no longer exist. Last, it drops the
  partitions that are past the longest window of any organization: one per transaction, with a
  lock timeout of two seconds and three attempts. A failed drop is counted
  (`rudix_ai_security_retention_errors_total`) and tried again the next day.
- Both tasks need the right to call the two functions. An installation with separate database
  roles must set `DATABASE_MAINTENANCE_URL` to `rudix_maintenance`. Without it the log line
  `ai_security.partition_step_failed` says so, and under strict RLS nothing is deleted.
- To delete an organization by hand, also run
  `DELETE FROM ai_activity_events WHERE organization_id = ...`, or leave it to the next run.

Retention of the AI Protect records:

| Table | Default | Per organization |
|---|---|---|
| `ai_activity_events` | `AI_SECURITY_EVENT_RETENTION_DAYS` = 90 | 7 to 730 days |
| `ai_security_issues`, with their links and notes | `AI_SECURITY_ISSUE_RETENTION_DAYS` = 365, counted from `last_seen_at` | 30 to 3650 days |
| `ai_security_daily_stats` | as long as issues, counted from their day | 30 to 3650 days |

Migrations `20261220_0001` to `20261220_0005` are additive: new tables and two functions, no
change to an existing table. Downgrading drops them with their data; scope labels, policies,
detectors, findings, issues, and notes cannot be recovered without a backup.

`20261220_0006` adds two columns to `documents` with constant defaults (no rewrite), and
`20261220_0007` builds one partial index concurrently; an interrupted build is repaired by
running the upgrade again. `20261220_0008` adds nullable columns to `chat_shares` and `webhooks`.
Downgrading `0006` makes restricted documents available to the assistant again, and downgrading
`0008` drops the encrypted webhook secrets, so webhooks are unsigned until they are rotated.

Findings are deleted with their document or detector. They have no retention of their
own.

### Converting a table (deferred, rehearsal required)

Converting the five tables is deferred. None of them is new, and all of them hold
production data. A conversion copies every row and needs these things first:

- a rehearsal on a staging copy at production volume, to measure backfill time and the
  length of the swap lock;
- a maintenance window for the swap, which holds `ACCESS EXCLUSIVE` on the table while it
  copies the delta and counts rows;
- a primary key of `(id, created_at)`, because PostgreSQL requires the partition key in
  every unique constraint. Unique indexes without `created_at` cannot be copied, and no
  foreign key can reference the table by `id` alone. For example,
  `authorization_conflicts.decision_log_id` blocks `authorization_decision_logs` until that
  foreign key is dropped.

The procedure uses `backend/scripts/partition_table.py`. It is never applied
automatically, and each subcommand that changes data accepts `--dry-run`, which prints the
SQL. The connection comes from `DATABASE_MIGRATION_URL`, or `DATABASE_URL` when that is
not set.

1. Set `RETENTION_ENABLED=false` for the whole conversion. Rows deleted after the backfill
   copied them make the swap's count check fail.
2. Run `plan <table>`. It shows the row estimate, the `created_at` range, the partitions,
   the copied and skipped indexes, the policies, and any blockers.
3. Run `create-shadow <table>`. It creates `<table>_partitioned` with the same columns,
   defaults, checks, outbound foreign keys, indexes, RLS policies and grants, the primary
   key `(id, created_at)`, and monthly partitions from the oldest row through next month.
   It also builds `(created_at, id)` on the source table concurrently, as the backfill
   cursor.
4. Run `backfill <table> --batch-size 5000`. It copies rows in `(created_at, id)` order,
   commits each batch, and uses `ON CONFLICT DO NOTHING`. It can be interrupted and resumes
   from the newest row already in the shadow.
5. Run `verify <table>`. It compares per-month row counts and checksums of the source table
   and the shadow.
6. In the window, run `swap <table> --lock-timeout 5s`. This is one transaction. It locks
   both tables, then:
   - copies new rows;
   - copies rows whose `updated_at` is at or after the shadow's creation time minus one
     hour;
   - checks that the row counts are equal;
   - renames `<table>` to `<table>_legacy_<yyyymm>` and the shadow to `<table>`;
   - moves the index and constraint names.
7. Run `verify <table> --against <table>_legacy_<yyyymm>`. Then re-run
   `deploy/sql/provision_roles.sql`, which is idempotent, and set `RETENTION_ENABLED` back.
8. Keep the legacy table for one release, then drop it with `drop-legacy` (next section).
   Rollback before that is a rename in the other direction. Rows written after the swap
   exist only in the new table and have to be copied back.

`tests/test_partitioning_pg.py` runs this procedure on a scratch table,
`rudix_partition_probe`, shaped like `usage_events`. It checks:

- that an interrupted backfill resumes to an exact copy;
- that the swap carries rows inserted and updated after the backfill;
- that `verify` matches;
- that a one-month range query scans one partition in `EXPLAIN`;
- that `ensure` creates next month and flips the gauge;
- that `drop_expired_partitions` removes old months;
- that `ensure` does nothing on the unpartitioned application tables.

### Dropping the legacy table (`drop-legacy`, R10-02)

No conversion has run anywhere yet, so no `<table>_legacy_<yyyymm>` table exists; this is
for operators after a conversion. Dropping the legacy table is optional and cannot be
undone: after the drop the only rollback is a restore from backup. Nothing runs it
automatically and no migration does it.

1. Take a backup and check that it restores
   ([runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md)). Keep it until the
   next release is out.
2. Dry run (the default; it changes nothing):

   ```bash
   python scripts/partition_table.py drop-legacy usage_events \
     --legacy usage_events_legacy_202701 [--min-age-days 30] [--stat-interval-seconds 5]
   ```

   It prints every check with `ok` or `FAILED` and counts only (never row contents), then
   the exact SQL it would run. Exit code 0 means every check passed.
3. Drop: repeat the command with `--confirm usage_events_legacy_202701` (the legacy name,
   exactly; any other value exits 2 and drops nothing). The tool takes `ACCESS EXCLUSIVE`
   on the legacy table under `SET LOCAL lock_timeout` (`--lock-timeout`, default `5s`),
   runs the checks again under that lock, and runs `DROP TABLE ... RESTRICT` in the same
   transaction. It logs `partition.legacy.dropped` with the two table names.

Exit codes: 0 dropped or a clean dry run, 1 a check failed or the database refused (for
example `lock_timeout` expired while another session held the legacy table: it prints the
error class and SQLSTATE, the transaction rolls back, and nothing is dropped), 2 usage.

| Check | Passes when |
|---|---|
| `name` | The name is `<table>_legacy_YYYYMM` (truncated to 63 characters like the swap does), the table exists, and it is a plain table, not `<table>`. |
| `partitioned` | `<table>` exists and is listed in `pg_partitioned_table`. |
| `age` | The legacy table is at least `--min-age-days` (default 30) old. The swap writes no comment on the legacy table, so the age is counted from the first day of the month after the suffix month (the latest the swap can have run). |
| `month_counts` | For every month in the legacy table the replacement has at least as many rows. Months that start before the retention cutoff (the shortest configured `RETENTION_<TABLE>_DAYS` or audit override, when `RETENTION_ENABLED=true`) are listed and skipped, because retention may have trimmed them. |
| `checksums` | Per-month checksums (as `verify` computes them) are equal for every month the replacement has not changed since the swap. A month counts as changed when the replacement holds a row in it with `created_at` or `updated_at` after the legacy table's newest timestamp; those months are listed, not compared. |
| `freshness` | The replacement's newest `created_at` is newer than the legacy table's, no legacy row (inside the retention window) is missing from the replacement, and no legacy row has a newer `updated_at` than its copy. A row written to or updated in the legacy table after the swap fails here. |
| `legacy_idle` | The legacy table's `pg_stat_user_tables` insert, update and delete counters are equal across two reads `--stat-interval-seconds` apart (nothing is still writing to it). Statistics can lag by a second; the content checks above do not depend on them. |
| `dependencies` | No foreign key, view, or column default of another table depends on the legacy table (`pg_constraint`, `pg_depend`). |

A failed check means: find out why before trying again. A short month or a missing row
usually means the application deleted rows in the replacement after the swap (or retention
ran with a window the tool does not know); a legacy row newer than its copy means something
still writes to the old name. The month check and the missing-row check can be slow on a
large table (they read both tables once); run the dry run outside peak hours.

`tests/test_partition_legacy_pg.py` converts a scratch table with create-shadow, backfill
and swap, then checks that a dry run drops nothing, that a missing or wrong `--confirm`
refuses, that a row written to the legacy table after the swap fails `freshness`, that a
month with fewer rows in the replacement fails `month_counts`, that a view blocks the drop,
that a session holding the legacy table makes the drop stop at `lock_timeout` (exit 1,
nothing dropped), and that a confirmed drop removes only the legacy table.

## Generated table reference

Everything between the markers below is generated from `app.models` (`Base.metadata`) and
`backend/app/db/rls.py` by `backend/scripts/export_schema_doc.py`; do not edit it by hand.
`tests/test_schema_doc.py` fails when the block drifts from the models. After a model or
migration change run `cd backend && .venv/bin/python scripts/export_schema_doc.py`. The
hand-written sections above describe intent and history; where they differ from this
reference, this reference matches the code.

<!-- generated:schema:start -->

<!-- Generated by backend/scripts/export_schema_doc.py; do not edit by hand. -->

Alembic head: `20261228_0010`. 175 tables (3 identity, 20 lookup, 28 none, 1 pending, 123 strict).

Columns: `Default` is `app` for a Python-side default, `db` for a server default.
RLS class: `strict`, `lookup` and `identity` are the lists in `app/db/rls.py`;
`pending` has a tenant column and no policy yet (`RLS_PENDING_TABLES`);
`none` has no `organization_id` column and no policy: a child reached through a
tenant-scoped parent, a per-user table, or a global table such as `organizations`.
The reference is read from the models; an index or constraint created only in a
migration is not listed (the hand-written sections name those).
Partitioning is not listed per table: `app/db/partitioning.py` acts on tables found in
`pg_partitioned_table` and no application table is registered as partitioned.

### `ab_experiment_runs`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `experiment_id` | UUID | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `comparison_report` | JSON | no | app |  |
| `triggered_by_id` | UUID | yes | no |  |
| `started_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(experiment_id) -> ab_experiments.id ON DELETE CASCADE`
  - `(triggered_by_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_ab_experiment_runs_ab_experiment_runs_status_allowed: status IN ('draft', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_ab_experiment_runs_experiment_id: (experiment_id, created_at)`

### `ab_experiment_variant_runs`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `experiment_run_id` | UUID | no | no |  |
| `variant_id` | UUID | no | no |  |
| `evaluation_run_id` | UUID | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `metrics_summary` | JSON | no | app |  |
| `error_detail` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(experiment_run_id) -> ab_experiment_runs.id ON DELETE CASCADE`
  - `(variant_id) -> ab_experiment_variants.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_ab_variant_runs_run_variant: (experiment_run_id, variant_id)`
- Check constraints:
  - `ck_ab_experiment_variant_runs_ab_experiment_variant_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_ab_variant_runs_evaluation_run_id: (evaluation_run_id)`
  - `idx_ab_variant_runs_experiment_run_id: (experiment_run_id)`

### `ab_experiment_variants`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `experiment_id` | UUID | no | no |  |
| `label` | VARCHAR(128) | no | no |  |
| `description` | TEXT | yes | no |  |
| `rag_profile_id` | UUID | yes | no |  |
| `rag_profile_version` | INTEGER | yes | no |  |
| `prompt_template_version_id` | UUID | yes | no |  |
| `model_profile_key` | VARCHAR(64) | yes | no |  |
| `config_snapshot` | JSON | no | app |  |
| `approval_status` | VARCHAR(32) | no | app |  |
| `approved_by_id` | UUID | yes | no |  |
| `approval_note` | TEXT | yes | no |  |
| `approved_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(approved_by_id) -> users.id ON DELETE SET NULL`
  - `(experiment_id) -> ab_experiments.id ON DELETE CASCADE`
  - `(prompt_template_version_id) -> prompt_template_versions.id ON DELETE SET NULL`
  - `(rag_profile_id) -> rag_profiles.id ON DELETE SET NULL`
- Check constraints:
  - `ck_ab_experiment_variants_ab_experiment_variants_approval_allowed: approval_status IN ('pending', 'approved', 'rejected')`
- Indexes:
  - `idx_ab_experiment_variants_experiment_id: (experiment_id)`

### `ab_experiments`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `evaluation_set_id` | UUID | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `metrics_config` | JSON | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_ab_experiments_ab_experiments_status_allowed: status IN ('draft', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_ab_experiments_organization_id: (organization_id)`

### `activity_timeline_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `chat_session_id` | UUID | no | no |  |
| `chat_message_id` | UUID | yes | no |  |
| `sequence` | INTEGER | no | no |  |
| `step_key` | VARCHAR(64) | no | no |  |
| `label` | VARCHAR(128) | no | no |  |
| `state` | VARCHAR(16) | no | app |  |
| `detail` | TEXT | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_message_id) -> chat_messages.id ON DELETE SET NULL`
  - `(chat_session_id) -> chat_sessions.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_activity_timeline_events_activity_timeline_events_state_allowed: state IN ('pending', 'running', 'success', 'warning', 'failed', 'skipped')`
- Indexes:
  - `idx_activity_timeline_events_message: (chat_message_id)`
  - `idx_activity_timeline_events_org_created: (organization_id, created_at DESC)`
  - `idx_activity_timeline_events_session_seq: (chat_session_id, sequence)`

### `agent_approvals`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `agent_run_id` | UUID | no | no |  |
| `agent_step_id` | UUID | yes | no |  |
| `tool_call_id` | UUID | yes | no |  |
| `requested_by_user_id` | UUID | yes | no |  |
| `decided_by_user_id` | UUID | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `request_summary` | TEXT | yes | no |  |
| `decision_reason` | TEXT | yes | no |  |
| `request_payload` | JSON | no | app |  |
| `decision_payload` | JSON | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `decided_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(agent_run_id) -> agent_runs.id ON DELETE CASCADE`
  - `(agent_step_id) -> agent_steps.id ON DELETE SET NULL`
  - `(decided_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(requested_by_user_id) -> users.id ON DELETE SET NULL`
  - `(tool_call_id) -> agent_tool_calls.id ON DELETE SET NULL`
- Check constraints:
  - `ck_agent_approvals_agent_approvals_status_allowed: status IN ('pending', 'approved', 'rejected', 'changes_requested', 'expired', 'cancelled')`
- Indexes:
  - `idx_agent_approvals_org_status: (organization_id, status)`
  - `idx_agent_approvals_run_status: (agent_run_id, status)`

### `agent_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `surface` | VARCHAR(16) | no | app |  |
| `objective` | TEXT | yes | no |  |
| `prompt_template_version_id` | UUID | yes | no |  |
| `max_steps` | INTEGER | yes | no |  |
| `max_parallel_tool_calls` | INTEGER | yes | no |  |
| `budget` | JSON | no | app |  |
| `costs` | JSON | no | app |  |
| `outcome` | JSON | no | app |  |
| `observations` | JSON | no | app |  |
| `total_cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `cancelled_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `trace_request_id` | VARCHAR(128) | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `error_details` | JSON | no | app |  |
| `policy_snapshot` | JSON | yes | no |  |
| `lease_owner` | VARCHAR(255) | yes | no |  |
| `lease_expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `request_snapshot` | JSON | yes | no |  |
| `resume_count` | INTEGER | no | app+db |  |
| `usage_ledger` | JSON | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(prompt_template_version_id) -> prompt_template_versions.id ON DELETE SET NULL`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_agent_runs_agent_runs_max_parallel_tool_calls_non_negative: max_parallel_tool_calls IS NULL OR max_parallel_tool_calls >= 0`
  - `ck_agent_runs_agent_runs_max_steps_non_negative: max_steps IS NULL OR max_steps >= 0`
  - `ck_agent_runs_agent_runs_status_allowed: status IN ('queued', 'planning', 'running', 'waiting_approval', 'completed', 'failed', 'cancelled')`
  - `ck_agent_runs_agent_runs_surface_allowed: surface IN ('api', 'mcp')`
  - `ck_agent_runs_agent_runs_total_cost_non_negative: total_cost_usd IS NULL OR total_cost_usd >= 0`
- Indexes:
  - `idx_agent_runs_lease: (status, lease_expires_at)`
  - `idx_agent_runs_org_status: (organization_id, status)`
  - `idx_agent_runs_org_user_created: (organization_id, user_id, created_at)`
  - `idx_agent_runs_prompt_template_version: (prompt_template_version_id)`
  - `idx_agent_runs_trace_request_id: (trace_request_id)`

### `agent_steps`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `agent_run_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `sequence` | INTEGER | no | no |  |
| `step_name` | VARCHAR(120) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `inputs` | JSON | no | app |  |
| `outputs` | JSON | no | app |  |
| `metrics` | JSON | no | app |  |
| `observation` | JSON | no | app |  |
| `error_message` | TEXT | yes | no |  |
| `error_details` | JSON | no | app |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(agent_run_id) -> agent_runs.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_agent_steps_agent_run_id: (agent_run_id, sequence)`
- Check constraints:
  - `ck_agent_steps_agent_steps_duration_non_negative: duration_ms IS NULL OR duration_ms >= 0`
  - `ck_agent_steps_agent_steps_sequence_non_negative: sequence >= 0`
  - `ck_agent_steps_agent_steps_status_allowed: status IN ('queued', 'running', 'waiting_approval', 'completed', 'failed', 'skipped', 'cancelled')`
- Indexes:
  - `idx_agent_steps_org_status: (organization_id, status)`
  - `idx_agent_steps_run_sequence: (agent_run_id, sequence)`

### `agent_tool_calls`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `agent_run_id` | UUID | no | no |  |
| `agent_step_id` | UUID | yes | no |  |
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `call_id` | VARCHAR(64) | no | no |  |
| `tool_name` | VARCHAR(120) | no | no |  |
| `surface` | VARCHAR(16) | no | app |  |
| `effect_policy` | VARCHAR(16) | no | app |  |
| `status` | VARCHAR(32) | no | app |  |
| `attempt_number` | INTEGER | no | app |  |
| `idempotency_key_hash` | VARCHAR(128) | yes | no |  |
| `arguments` | JSON | no | app |  |
| `output` | JSON | no | app |  |
| `error` | JSON | no | app |  |
| `input_size_bytes` | INTEGER | yes | no |  |
| `output_size_bytes` | INTEGER | yes | no |  |
| `latency_ms` | INTEGER | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(agent_run_id) -> agent_runs.id ON DELETE CASCADE`
  - `(agent_step_id) -> agent_steps.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_agent_tool_calls_call_id: (call_id)`
- Check constraints:
  - `ck_agent_tool_calls_agent_tool_calls_attempt_number_positive: attempt_number >= 1`
  - `ck_agent_tool_calls_agent_tool_calls_effect_policy_allowed: effect_policy IN ('read_only', 'side_effect')`
  - `ck_agent_tool_calls_agent_tool_calls_input_size_non_negative: input_size_bytes IS NULL OR input_size_bytes >= 0`
  - `ck_agent_tool_calls_agent_tool_calls_latency_non_negative: latency_ms IS NULL OR latency_ms >= 0`
  - `ck_agent_tool_calls_agent_tool_calls_output_size_non_negative: output_size_bytes IS NULL OR output_size_bytes >= 0`
  - `ck_agent_tool_calls_agent_tool_calls_status_allowed: status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')`
  - `ck_agent_tool_calls_agent_tool_calls_surface_allowed: surface IN ('api', 'mcp')`
- Indexes:
  - `idx_agent_tool_calls_org_status: (organization_id, status)`
  - `idx_agent_tool_calls_run_idem: (agent_run_id, idempotency_key_hash)`
  - `idx_agent_tool_calls_run_status: (agent_run_id, status)`
  - `idx_agent_tool_calls_tool_name: (tool_name)`

### `agent_tool_policy_overrides`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `updated_by_user_id` | UUID | yes | no |  |
| `tool_name` | VARCHAR(120) | no | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `approval_required` | BOOLEAN | yes | no |  |
| `required_roles` | JSON | yes | no |  |
| `max_calls_per_run` | INTEGER | yes | no |  |
| `max_input_bytes` | INTEGER | yes | no |  |
| `max_output_bytes` | INTEGER | yes | no |  |
| `timeout_ms` | INTEGER | yes | no |  |
| `max_retry_attempts` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_agent_tool_policy_org_tool: (organization_id, tool_name)`
- Check constraints:
  - `ck_agent_tool_policy_overrides_agent_tool_policy_input_bytes_min: max_input_bytes IS NULL OR max_input_bytes >= 512`
  - `ck_agent_tool_policy_overrides_agent_tool_policy_max_calls_positive: max_calls_per_run IS NULL OR max_calls_per_run >= 1`
  - `ck_agent_tool_policy_overrides_agent_tool_policy_output_bytes_min: max_output_bytes IS NULL OR max_output_bytes >= 512`
  - `ck_agent_tool_policy_overrides_agent_tool_policy_retry_non_negative: max_retry_attempts IS NULL OR max_retry_attempts >= 0`
  - `ck_agent_tool_policy_overrides_agent_tool_policy_timeout_min: timeout_ms IS NULL OR timeout_ms >= 100`
- Indexes:
  - `idx_agent_tool_policy_org: (organization_id)`

### `agent_trace_retention_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `updated_by_user_id` | UUID | yes | no |  |
| `retain_days` | INTEGER | no | app |  |
| `redact_prompts` | BOOLEAN | no | app |  |
| `redact_raw_content` | BOOLEAN | no | app |  |
| `redact_tool_arguments` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_agent_trace_retention_policies_organization_id: (organization_id)`
- Check constraints:
  - `ck_agent_trace_retention_policies_trace_retention_retain_days_max_ten_years: retain_days <= 3650`
  - `ck_agent_trace_retention_policies_trace_retention_retain_days_positive: retain_days >= 1`
- Indexes:
  - `idx_trace_retention_org: (organization_id)`

### `agent_trace_share_tokens`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `agent_run_id` | UUID | no | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `token_hash` | VARCHAR(64) | no | no |  |
| `label` | VARCHAR(200) | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `revoked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(agent_run_id) -> agent_runs.id ON DELETE CASCADE`
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_agent_trace_share_tokens_token_hash: (token_hash)`
- Indexes:
  - `idx_trace_share_tokens_hash: unique (token_hash)`
  - `idx_trace_share_tokens_org: (organization_id)`
  - `idx_trace_share_tokens_run: (agent_run_id)`

### `ai_activity_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `id` | UUID | no | app | yes |
| `occurred_at` | TIMESTAMP WITH TIME ZONE | no | no | yes |
| `organization_id` | UUID | no | no |  |
| `sequence` | BIGINT | no | no |  |
| `idempotency_key` | VARCHAR(128) | no | no |  |
| `surface` | VARCHAR(16) | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `outcome` | VARCHAR(16) | no | app |  |
| `actor_user_id` | UUID | yes | no |  |
| `agent_id` | UUID | yes | no |  |
| `agent_run_id` | UUID | yes | no |  |
| `chat_session_id` | UUID | yes | no |  |
| `chat_message_id` | UUID | yes | no |  |
| `tool_name` | VARCHAR(120) | yes | no |  |
| `destination_type` | VARCHAR(32) | yes | no |  |
| `destination_id` | VARCHAR(255) | yes | no |  |
| `destination_scope_label_id` | UUID | yes | no |  |
| `audience_kind` | VARCHAR(16) | yes | no |  |
| `audience_size` | INTEGER | yes | no |  |
| `document_ids` | JSON | no | app |  |
| `document_count` | INTEGER | no | app |  |
| `collection_ids` | JSON | no | app |  |
| `scope_label_ids` | JSON | no | app |  |
| `sensitive_finding_count` | INTEGER | no | app |  |
| `restricted_topic_ids` | JSON | no | app |  |
| `high_confidence_topic_ids` | JSON | yes | no |  |
| `output_finding_count` | INTEGER | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id, occurred_at)
- Unique constraints:
  - `uq_ai_activity_events_idempotency: (organization_id, idempotency_key, occurred_at)`
  - `uq_ai_activity_events_sequence: (organization_id, sequence, occurred_at)`
- Check constraints:
  - `ck_ai_activity_events_audience_allowed: audience_kind IS NULL OR audience_kind IN ('users', 'organization', 'channel', 'external', 'public')`
  - `ck_ai_activity_events_destination_allowed: destination_type IS NULL OR destination_type IN ('bot_channel', 'answer_share', 'chat_share', 'agent_trace_share', 'webhook', 'mcp_server')`
  - `ck_ai_activity_events_document_count_not_negative: document_count >= 0`
  - `ck_ai_activity_events_kind_allowed: kind IN ('prompt', 'retrieve', 'generate', 'tool_read', 'tool_write', 'tool_delete', 'send', 'share')`
  - `ck_ai_activity_events_outcome_allowed: outcome IN ('succeeded', 'failed', 'denied')`
  - `ck_ai_activity_events_surface_allowed: surface IN ('web', 'api', 'bot', 'mcp', 'automation')`
- Indexes:
  - `idx_ai_activity_events_actor: (organization_id, actor_user_id, occurred_at)`
  - `idx_ai_activity_events_org_time: (organization_id, occurred_at)`
  - `idx_ai_activity_events_run: (organization_id, agent_run_id, occurred_at)`
  - `idx_ai_activity_events_session: (organization_id, chat_session_id, occurred_at)`

### `ai_security_daily_stats`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `day` | DATE | no | no |  |
| `metric` | VARCHAR(24) | no | no |  |
| `slot` | VARCHAR(160) | no | no |  |
| `source` | VARCHAR(16) | yes | no |  |
| `agent_id` | UUID | yes | no |  |
| `policy_id` | UUID | yes | no |  |
| `threat_type` | VARCHAR(48) | yes | no |  |
| `topic_id` | UUID | yes | no |  |
| `confidence` | VARCHAR(8) | yes | no |  |
| `count` | INTEGER | no | no |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_ai_security_daily_stats_slot: (organization_id, day, slot)`
- Check constraints:
  - `ck_ai_security_daily_stats_count_not_negative: count >= 0`
  - `ck_ai_security_daily_stats_metric_allowed: metric IN ('issues_opened', 'topic_detected', 'engine_active', 'topics_active')`

### `ai_security_engine_state`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no | yes |
| `last_sequence` | BIGINT | no | app+db |  |
| `processed_sequence` | BIGINT | no | app+db |  |
| `dispatched_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `topics_sequence` | BIGINT | no | app+db |  |
| `topics_dispatched_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `purged_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (organization_id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_ai_security_engine_state_cursor_not_ahead: processed_sequence <= last_sequence`
  - `ck_ai_security_engine_state_topics_not_ahead: topics_sequence <= processed_sequence`

### `ai_security_issue_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `issue_id` | UUID | no | no |  |
| `event_id` | UUID | no | no |  |
| `event_sequence` | BIGINT | no | no |  |
| `event_occurred_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(issue_id) -> ai_security_issues.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_ai_security_issue_events: (issue_id, event_id)`
- Indexes:
  - `idx_ai_security_issue_events_order: (issue_id, event_sequence)`
  - `idx_ai_security_issue_events_org: (organization_id)`

### `ai_security_issue_notes`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `issue_id` | UUID | no | no |  |
| `author_user_id` | UUID | yes | no |  |
| `body` | VARCHAR(4000) | no | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(author_user_id) -> users.id ON DELETE SET NULL`
  - `(issue_id) -> ai_security_issues.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_ai_security_issue_notes_author: (author_user_id)`
  - `idx_ai_security_issue_notes_issue: (issue_id, created_at)`
  - `idx_ai_security_issue_notes_org: (organization_id)`

### `ai_security_issues`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `policy_id` | UUID | yes | no |  |
| `policy_version` | INTEGER | no | no |  |
| `detector` | VARCHAR(32) | no | no |  |
| `threat_type` | VARCHAR(48) | no | no |  |
| `severity` | VARCHAR(16) | no | no |  |
| `severity_is_manual` | BOOLEAN | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `correlation_key` | VARCHAR(80) | no | no |  |
| `source` | VARCHAR(16) | no | app+db |  |
| `title` | VARCHAR(200) | no | no |  |
| `assignee_user_id` | UUID | yes | no |  |
| `actor_user_id` | UUID | yes | no |  |
| `agent_id` | UUID | yes | no |  |
| `agent_run_id` | UUID | yes | no |  |
| `chat_session_id` | UUID | yes | no |  |
| `first_seen_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `last_event_sequence` | BIGINT | no | app |  |
| `event_count` | INTEGER | no | app |  |
| `resource_count` | INTEGER | no | app |  |
| `out_of_scope_resource_count` | INTEGER | no | app |  |
| `resource_ids` | JSON | no | app |  |
| `out_of_scope_resource_ids` | JSON | no | app |  |
| `resolution_note` | VARCHAR(2000) | yes | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(actor_user_id) -> users.id ON DELETE SET NULL`
  - `(assignee_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(policy_id) -> ai_security_policies.id ON DELETE SET NULL`
- Check constraints:
  - `ck_ai_security_issues_detector_allowed: detector IN ('cross_scope_exposure', 'mass_destructive_writes', 'data_harvesting', 'broad_sharing', 'restricted_topic', 'sensitive_output')`
  - `ck_ai_security_issues_severity_allowed: severity IN ('low', 'medium', 'high', 'critical')`
  - `ck_ai_security_issues_source_allowed: source IN ('assistant', 'agent', 'mcp')`
  - `ck_ai_security_issues_status_allowed: status IN ('open', 'acknowledged', 'resolved', 'false_positive')`
  - `ck_ai_security_issues_threat_type_allowed: threat_type IN ('sensitive_data_exfiltration', 'mass_destructive_writes', 'data_harvesting', 'broad_sharing', 'restricted_topic', 'sensitive_data_in_output')`
- Indexes:
  - `idx_ai_security_issues_actor: (actor_user_id)`
  - `idx_ai_security_issues_assignee: (assignee_user_id)`
  - `idx_ai_security_issues_key: (organization_id, policy_id, correlation_key)`
  - `idx_ai_security_issues_org_created: (organization_id, created_at)`
  - `idx_ai_security_issues_org_seen: (organization_id, last_seen_at, id)`
  - `idx_ai_security_issues_policy: (policy_id)`
  - `uq_ai_security_issues_unresolved: unique (organization_id, policy_id, correlation_key)`

### `ai_security_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `detector` | VARCHAR(32) | no | no |  |
| `is_builtin` | BOOLEAN | no | app |  |
| `enabled` | BOOLEAN | no | app |  |
| `severity` | VARCHAR(16) | no | no |  |
| `thresholds` | JSON | no | app |  |
| `applies_to` | VARCHAR(16) | no | app |  |
| `agent_ids` | JSON | no | app |  |
| `action` | VARCHAR(20) | no | app |  |
| `version` | INTEGER | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_ai_security_policies_name: (organization_id, name)`
- Check constraints:
  - `ck_ai_security_policies_action_allowed: action IN ('record', 'alert', 'require_approval', 'block')`
  - `ck_ai_security_policies_applies_to_allowed: applies_to IN ('all', 'agents', 'assistant', 'listed')`
  - `ck_ai_security_policies_detector_allowed: detector IN ('cross_scope_exposure', 'mass_destructive_writes', 'data_harvesting', 'broad_sharing', 'restricted_topic', 'sensitive_output')`
  - `ck_ai_security_policies_severity_allowed: severity IN ('low', 'medium', 'high', 'critical')`
  - `ck_ai_security_policies_version_positive: version >= 1`
- Indexes:
  - `idx_ai_security_policies_created_by: (created_by_id)`
  - `idx_ai_security_policies_updated_by: (updated_by_id)`
  - `uq_ai_security_policies_builtin: unique (organization_id, detector)`

### `answer_shares`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `chat_message_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `shared_by_user_id` | UUID | no | no |  |
| `token` | VARCHAR(86) | no | no |  |
| `access_mode` | VARCHAR(32) | no | app |  |
| `allowed_user_ids` | JSON | yes | no |  |
| `password_hash` | VARCHAR(255) | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `is_revoked` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_message_id) -> chat_messages.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(shared_by_user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_answer_shares_token: (token)`
- Indexes:
  - `idx_answer_shares_message: (chat_message_id)`
  - `idx_answer_shares_org: (organization_id)`
  - `idx_answer_shares_token: unique (token)`

### `api_keys`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(256) | no | no |  |
| `description` | TEXT | yes | no |  |
| `key_prefix` | VARCHAR(32) | no | no |  |
| `key_hash` | VARCHAR(64) | no | no |  |
| `scopes` | JSONB | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_ip` | VARCHAR(64) | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_api_keys_key_hash: (key_hash)`
- Indexes:
  - `idx_api_keys_key_hash: (key_hash)`
  - `idx_api_keys_org_id: (organization_id)`

### `audit_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `action` | VARCHAR(128) | no | no |  |
| `resource_type` | VARCHAR(64) | no | no |  |
| `resource_id` | UUID | yes | no |  |
| `metadata` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Indexes:
  - `idx_audit_logs_org_created: (organization_id, created_at)`
  - `idx_audit_logs_user_created: (user_id, created_at)`

### `auth_one_time_tokens`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `purpose` | VARCHAR(32) | no | no |  |
| `token_hash` | VARCHAR(64) | no | no |  |
| `user_id` | UUID | yes | no |  |
| `organization_id` | UUID | yes | no |  |
| `session_id` | UUID | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `consumed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `attempt_count` | INTEGER | no | app+db |  |
| `max_attempts` | INTEGER | no | app+db |  |
| `created_ip` | VARCHAR(64) | yes | no |  |
| `metadata` | JSON | no | app+db |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_auth_one_time_tokens_token_hash: (token_hash)`
- Check constraints:
  - `ck_auth_one_time_tokens_attempt_count_non_negative: attempt_count >= 0`
  - `ck_auth_one_time_tokens_max_attempts_positive: max_attempts >= 1`
  - `ck_auth_one_time_tokens_purpose_allowed: purpose IN ('email_verification', 'password_reset', 'mfa_challenge', 'mfa_enrolment', 'step_up', 'saml_request', 'saml_assertion', 'reauth')`
- Indexes:
  - `idx_auth_one_time_tokens_expires: (expires_at)`
  - `idx_auth_one_time_tokens_org: (organization_id)`
  - `idx_auth_one_time_tokens_purpose_consumed: (purpose, consumed_at)`
  - `idx_auth_one_time_tokens_user_purpose: (user_id, purpose)`

### `auth_refresh_sessions`

RLS class: `identity`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `session_id` | UUID | no | no |  |
| `refresh_token_hash` | VARCHAR(64) | no | no |  |
| `refresh_token_jti` | VARCHAR(64) | no | no |  |
| `device_name` | VARCHAR(255) | yes | no |  |
| `user_agent` | VARCHAR(512) | yes | no |  |
| `ip_address` | VARCHAR(64) | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `revoked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `revoked_reason` | VARCHAR(64) | yes | no |  |
| `auth_method` | VARCHAR(16) | no | app+db |  |
| `mfa_verified_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `sso_organization_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(sso_organization_id) -> organizations.id ON DELETE SET NULL`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_auth_refresh_sessions_refresh_token_hash: (refresh_token_hash)`
  - `uq_auth_refresh_sessions_refresh_token_jti: (refresh_token_jti)`
- Check constraints:
  - `ck_auth_refresh_sessions_auth_method_allowed: auth_method IN ('password', 'sso')`
- Indexes:
  - `idx_auth_refresh_sessions_expires: (expires_at)`
  - `idx_auth_refresh_sessions_org: (organization_id, created_at)`
  - `idx_auth_refresh_sessions_revoked: (revoked_at)`
  - `idx_auth_refresh_sessions_session: (session_id)`
  - `idx_auth_refresh_sessions_sso_org: (sso_organization_id)`
  - `idx_auth_refresh_sessions_token_hash: (refresh_token_hash)`
  - `idx_auth_refresh_sessions_user: (user_id, created_at)`

### `authorization_conflicts`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `role_name` | VARCHAR(64) | yes | no |  |
| `subject_type` | VARCHAR(32) | no | no |  |
| `subject_value` | VARCHAR(255) | no | no |  |
| `resource_type` | VARCHAR(128) | no | no |  |
| `resource_id` | VARCHAR(255) | yes | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `conflict_type` | VARCHAR(64) | no | no |  |
| `severity` | VARCHAR(16) | no | app |  |
| `status` | VARCHAR(32) | no | app |  |
| `detected_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `conflict_summary` | TEXT | yes | no |  |
| `grant_id` | UUID | yes | no |  |
| `deny_id` | UUID | yes | no |  |
| `decision_log_id` | UUID | yes | no |  |
| `context` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_authorization_conflicts_authorization_conflicts_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_authorization_conflicts_authorization_conflicts_severity_allowed: severity IN ('low', 'medium', 'high', 'critical')`
  - `ck_authorization_conflicts_authorization_conflicts_status_allowed: status IN ('open', 'investigating', 'resolved', 'dismissed')`
- Indexes:
  - `idx_authorization_conflicts_org_detected: (organization_id, detected_at)`
  - `idx_authorization_conflicts_org_resource: (organization_id, resource_type, resource_id)`
  - `idx_authorization_conflicts_org_status: (organization_id, status)`

### `authorization_decision_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `role_name` | VARCHAR(64) | yes | no |  |
| `subject_type` | VARCHAR(32) | no | no |  |
| `subject_value` | VARCHAR(255) | no | no |  |
| `resource_type` | VARCHAR(128) | no | no |  |
| `resource_id` | VARCHAR(255) | yes | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `decision` | VARCHAR(16) | no | no |  |
| `matched_rule` | VARCHAR(128) | yes | no |  |
| `deny_reason` | VARCHAR(128) | yes | no |  |
| `request_id` | VARCHAR(128) | yes | no |  |
| `policy_version` | VARCHAR(64) | yes | no |  |
| `trace` | JSON | no | app |  |
| `context` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_authorization_decision_logs_authorization_decision_logs_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_authorization_decision_logs_authorization_decision_logs_decision_allowed: decision IN ('allow', 'deny')`
- Indexes:
  - `idx_authorization_decision_logs_org_action: (organization_id, action)`
  - `idx_authorization_decision_logs_org_created: (organization_id, created_at)`
  - `idx_authorization_decision_logs_org_resource: (organization_id, resource_type, resource_id)`
  - `idx_authorization_decision_logs_org_user: (organization_id, user_id)`

### `authorization_decision_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `role_name` | VARCHAR(64) | yes | no |  |
| `subject_type` | VARCHAR(32) | no | no |  |
| `subject_value` | VARCHAR(255) | no | no |  |
| `resource_type` | VARCHAR(128) | no | no |  |
| `resource_id` | VARCHAR(255) | yes | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `decision` | VARCHAR(16) | no | no |  |
| `matched_rule` | VARCHAR(128) | yes | no |  |
| `deny_reason` | VARCHAR(128) | yes | no |  |
| `request_id` | VARCHAR(128) | yes | no |  |
| `policy_version` | VARCHAR(64) | yes | no |  |
| `trace` | JSON | no | app |  |
| `context` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_authorization_decision_logs_authorization_decision_logs_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_authorization_decision_logs_authorization_decision_logs_decision_allowed: decision IN ('allow', 'deny')`
- Indexes:
  - `idx_authorization_decision_logs_org_action: (organization_id, action)`
  - `idx_authorization_decision_logs_org_created: (organization_id, created_at)`
  - `idx_authorization_decision_logs_org_resource: (organization_id, resource_type, resource_id)`
  - `idx_authorization_decision_logs_org_user: (organization_id, user_id)`

### `automation_org_settings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `monthly_budget_usd` | FLOAT | yes | no |  |
| `email_allowed` | BOOLEAN | no | app |  |
| `budget_month` | VARCHAR(7) | yes | no |  |
| `budget_used_usd` | FLOAT | no | app |  |
| `budget_warned` | VARCHAR(16) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_org_settings_org: (organization_id)`
- Check constraints:
  - `ck_automation_org_settings_budget_not_negative: monthly_budget_usd IS NULL OR monthly_budget_usd >= 0`

### `automation_result_parts`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `result_id` | UUID | no | no |  |
| `position` | INTEGER | no | no |  |
| `type` | VARCHAR(16) | no | no |  |
| `content` | JSON | no | app |  |
| `source_count` | INTEGER | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(result_id) -> automation_results.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_result_parts_position: (result_id, position)`
- Check constraints:
  - `ck_automation_result_parts_type_allowed: type IN ('text', 'list', 'table', 'pairs', 'figures')`
- Indexes:
  - `idx_automation_result_parts_org: (organization_id)`

### `automation_result_reads`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `result_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `opened_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `rating` | VARCHAR(16) | yes | no |  |
| `rating_reason` | VARCHAR(32) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(result_id) -> automation_results.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_result_reads_user: (result_id, user_id)`
- Check constraints:
  - `ck_automation_result_reads_rating_allowed: rating IS NULL OR rating IN ('useful', 'not_useful')`
- Indexes:
  - `idx_automation_result_reads_org: (organization_id)`
  - `idx_automation_result_reads_user: (user_id)`

### `automation_result_sources`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `part_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `cited` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(part_id) -> automation_result_parts.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_result_sources_document: (part_id, document_id)`
- Indexes:
  - `idx_automation_result_sources_document: (document_id)`
  - `idx_automation_result_sources_org: (organization_id)`

### `automation_results`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `automation_id` | UUID | no | no |  |
| `run_id` | UUID | no | no |  |
| `owner_id` | UUID | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `summary_counts` | JSON | no | app |  |
| `late` | BOOLEAN | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `notified_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(automation_id) -> automations.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE CASCADE`
  - `(run_id) -> automation_runs.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_results_run: (run_id)`
- Check constraints:
  - `ck_automation_results_kind_allowed: kind IN ('news', 'nothing_new', 'preview')`
- Indexes:
  - `idx_automation_results_automation: (automation_id, created_at)`
  - `idx_automation_results_expires: (expires_at)`
  - `idx_automation_results_inbox: (organization_id, owner_id, created_at)`
  - `idx_automation_results_owner: (owner_id)`

### `automation_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `automation_id` | UUID | no | no |  |
| `tick_key` | VARCHAR(120) | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `outcome_code` | VARCHAR(40) | yes | no |  |
| `planned_for` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `retry_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `attempt` | INTEGER | no | app |  |
| `lease_owner` | VARCHAR(64) | yes | no |  |
| `lease_expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `settings_snapshot` | JSON | no | app |  |
| `revision` | INTEGER | no | app |  |
| `recipe_version` | INTEGER | no | app |  |
| `fingerprint` | VARCHAR(64) | yes | no |  |
| `documents_checked` | INTEGER | no | app |  |
| `documents_changed` | INTEGER | no | app |  |
| `model_calls` | INTEGER | no | app |  |
| `input_tokens` | INTEGER | no | app |  |
| `output_tokens` | INTEGER | no | app |  |
| `cost_usd` | FLOAT | no | app |  |
| `cost_reserved_usd` | FLOAT | no | app |  |
| `step_log` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(automation_id) -> automations.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_automation_runs_tick: (automation_id, tick_key)`
- Check constraints:
  - `ck_automation_runs_kind_allowed: kind IN ('schedule', 'event', 'manual', 'preview')`
  - `ck_automation_runs_status_allowed: status IN ('queued', 'running', 'finished', 'skipped', 'failed', 'cancelled')`
- Indexes:
  - `idx_automation_runs_automation: (automation_id, created_at)`
  - `idx_automation_runs_live: (status, lease_expires_at)`
  - `idx_automation_runs_org_created: (organization_id, created_at)`
  - `idx_automation_runs_org_status: (organization_id, status)`

### `automation_seen_documents`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `automation_id` | UUID | no | no | yes |
| `document_id` | UUID | no | no | yes |
| `organization_id` | UUID | no | no |  |
| `marker` | VARCHAR(80) | no | no |  |

- Primary key: (automation_id, document_id)
- Foreign keys:
  - `(automation_id) -> automations.id ON DELETE CASCADE`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_automation_seen_documents_document: (document_id)`
  - `idx_automation_seen_documents_org: (organization_id)`

### `automations`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `owner_id` | UUID | yes | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `recipe_key` | VARCHAR(40) | no | no |  |
| `recipe_version` | INTEGER | no | app |  |
| `settings` | JSON | no | app |  |
| `trigger_type` | VARCHAR(16) | no | no |  |
| `schedule` | JSON | no | app |  |
| `cron` | VARCHAR(100) | yes | no |  |
| `timezone` | VARCHAR(64) | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `pause_reason` | VARCHAR(64) | yes | no |  |
| `paused_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `next_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_success_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_news_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_outcome_code` | VARCHAR(40) | yes | no |  |
| `last_fingerprint` | VARCHAR(64) | yes | no |  |
| `memory` | JSON | no | app |  |
| `failure_count` | INTEGER | no | app |  |
| `email_enabled` | BOOLEAN | no | app |  |
| `notify_when_empty` | BOOLEAN | no | app |  |
| `answer_language` | VARCHAR(24) | no | app |  |
| `ends_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `max_cost_usd` | FLOAT | yes | no |  |
| `revision` | INTEGER | no | app |  |
| `idempotency_key` | VARCHAR(80) | yes | no |  |
| `request_hash` | VARCHAR(64) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_automations_idempotency: (organization_id, owner_id, idempotency_key)`
- Check constraints:
  - `ck_automations_only_active_is_due: status = 'active' OR next_run_at IS NULL`
  - `ck_automations_paused_has_reason: (status = 'paused') = (pause_reason IS NOT NULL)`
  - `ck_automations_status_allowed: status IN ('draft', 'active', 'paused')`
  - `ck_automations_trigger_allowed: trigger_type IN ('schedule', 'event', 'manual')`
- Indexes:
  - `idx_automations_due: (next_run_at)`
  - `idx_automations_org_owner: (organization_id, owner_id, status)`
  - `idx_automations_owner: (owner_id)`

### `billing_customers`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(16) | no | no |  |
| `provider_customer_id` | VARCHAR(255) | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_billing_customers_organization_id: (organization_id)`
  - `uq_billing_customers_provider_customer: (provider, provider_customer_id)`

### `billing_invoices`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(16) | no | no |  |
| `provider_invoice_id` | VARCHAR(255) | no | no |  |
| `number` | VARCHAR(64) | yes | no |  |
| `status` | VARCHAR(24) | no | no |  |
| `currency` | VARCHAR(3) | no | no |  |
| `amount_due_minor` | BIGINT | no | app |  |
| `amount_paid_minor` | BIGINT | no | app |  |
| `hosted_invoice_url` | VARCHAR(2048) | yes | no |  |
| `invoice_pdf_url` | VARCHAR(2048) | yes | no |  |
| `period_start` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `period_end` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `issued_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_billing_invoices_provider_invoice: (provider, provider_invoice_id)`
- Indexes:
  - `idx_billing_invoices_org_issued: (organization_id, issued_at)`

### `billing_plans`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `plan_key` | VARCHAR(64) | no | no |  |
| `display_name` | VARCHAR(120) | no | no |  |
| `is_active` | BOOLEAN | no | app+db |  |
| `sort_order` | INTEGER | no | app+db |  |
| `quota_limits` | JSON | no | app+db |  |
| `stage_limits` | JSON | yes | no |  |
| `provider_prices` | JSON | no | app+db |  |
| `display_prices` | JSON | no | app+db |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Unique constraints:
  - `uq_billing_plans_plan_key: (plan_key)`

### `billing_subscriptions`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(16) | no | no |  |
| `provider_subscription_id` | VARCHAR(255) | no | no |  |
| `plan_key` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(24) | no | no |  |
| `billing_interval` | VARCHAR(8) | yes | no |  |
| `current_period_start` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `current_period_end` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `cancel_at_period_end` | BOOLEAN | no | app+db |  |
| `grace_until` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_event_created_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_synced_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `reconcile_attempted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_billing_subscriptions_provider_subscription: (provider, provider_subscription_id)`
- Check constraints:
  - `ck_billing_subscriptions_status_allowed: status IN ('incomplete', 'incomplete_expired', 'trialing', 'active', 'past_due', 'canceled', 'unpaid', 'paused')`
- Indexes:
  - `idx_billing_subscriptions_org: (organization_id)`

### `billing_webhook_events`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `provider` | VARCHAR(16) | no | no |  |
| `event_id` | VARCHAR(255) | no | no |  |
| `event_type` | VARCHAR(128) | no | no |  |
| `event_created_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `organization_id` | UUID | yes | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `payload_sha256` | VARCHAR(64) | no | no |  |
| `received_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `processed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_billing_webhook_events_provider_event: (provider, event_id)`
- Check constraints:
  - `ck_billing_webhook_events_status_allowed: status IN ('received', 'processed', 'ignored', 'failed')`
- Indexes:
  - `idx_billing_webhook_events_org: (organization_id)`
  - `idx_billing_webhook_events_received: (received_at)`

### `bot_installations`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(16) | no | no |  |
| `external_workspace_id` | VARCHAR(255) | no | no |  |
| `external_tenant_id` | VARCHAR(255) | no | app |  |
| `external_team_id` | VARCHAR(255) | no | app |  |
| `display_name` | VARCHAR(255) | yes | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `default_source_scope` | JSON | no | app |  |
| `config` | JSON | no | app |  |
| `encrypted_bot_token` | TEXT | yes | no |  |
| `bot_token_key_id` | VARCHAR(128) | yes | no |  |
| `bot_token_algorithm` | VARCHAR(64) | yes | no |  |
| `bot_token_fingerprint` | VARCHAR(64) | yes | no |  |
| `bot_token_scopes` | JSON | no | app |  |
| `bot_token_expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `installed_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(installed_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_bot_installations_external_scope: (provider, external_workspace_id, external_tenant_id, external_team_id)`
- Check constraints:
  - `ck_bot_installations_bot_installations_provider_allowed: provider IN ('slack', 'teams')`
  - `ck_bot_installations_bot_installations_status_allowed: status IN ('enabled', 'disabled')`
- Indexes:
  - `idx_bot_installations_external: (provider, external_workspace_id)`
  - `idx_bot_installations_org_provider: (organization_id, provider)`

### `bot_user_mappings`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `installation_id` | UUID | no | no |  |
| `rudix_user_id` | UUID | no | no |  |
| `external_user_id` | VARCHAR(255) | no | no |  |
| `external_email` | VARCHAR(255) | yes | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(installation_id) -> bot_installations.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(rudix_user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_bot_user_mappings_external_user: (installation_id, external_user_id)`
- Check constraints:
  - `ck_bot_user_mappings_bot_user_mappings_status_allowed: status IN ('active', 'disabled')`
- Indexes:
  - `idx_bot_user_mappings_installation: (installation_id)`
  - `idx_bot_user_mappings_org_user: (organization_id, rudix_user_id)`

### `chat_messages`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `chat_session_id` | UUID | no | no |  |
| `role` | VARCHAR(32) | no | app |  |
| `content` | TEXT | no | no |  |
| `confidence_score` | FLOAT | yes | no |  |
| `latency_ms` | INTEGER | yes | no |  |
| `model_name` | VARCHAR(128) | yes | no |  |
| `token_input_count` | INTEGER | yes | no |  |
| `token_output_count` | INTEGER | yes | no |  |
| `cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `prompt_template_version_id` | UUID | yes | no |  |
| `trust_metadata_json` | JSONB | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_session_id) -> chat_sessions.id ON DELETE CASCADE`
  - `(prompt_template_version_id) -> prompt_template_versions.id ON DELETE SET NULL`
- Check constraints:
  - `ck_chat_messages_chat_messages_cost_non_negative: cost_usd IS NULL OR cost_usd >= 0`
  - `ck_chat_messages_chat_messages_input_tokens_non_negative: token_input_count IS NULL OR token_input_count >= 0`
  - `ck_chat_messages_chat_messages_latency_non_negative: latency_ms IS NULL OR latency_ms >= 0`
  - `ck_chat_messages_chat_messages_output_tokens_non_negative: token_output_count IS NULL OR token_output_count >= 0`
  - `ck_chat_messages_chat_messages_role_allowed: role IN ('user', 'assistant', 'system')`
- Indexes:
  - `idx_chat_messages_prompt_template_version: (prompt_template_version_id)`
  - `idx_chat_messages_session: (chat_session_id, created_at)`

### `chat_sessions`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `title` | VARCHAR(255) | yes | no |  |
| `history_summary` | TEXT | yes | no |  |
| `history_summary_message_count` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Indexes:
  - `idx_chat_sessions_org_created: (organization_id, created_at DESC)`
  - `idx_chat_sessions_org_user_updated: (organization_id, user_id, updated_at DESC, id DESC)`
  - `idx_chat_sessions_user: (user_id, created_at)`

### `chat_shares`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `chat_session_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `shared_by_user_id` | UUID | no | no |  |
| `token` | VARCHAR(86) | no | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `content_until` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `is_revoked` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_session_id) -> chat_sessions.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(shared_by_user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_chat_shares_token: (token)`
- Indexes:
  - `idx_chat_shares_org_created: (organization_id, created_at DESC)`
  - `idx_chat_shares_session: (chat_session_id)`
  - `idx_chat_shares_token: unique (token)`

### `citations`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `chat_message_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `chunk_id` | UUID | no | no |  |
| `page_number` | INTEGER | yes | no |  |
| `text_snippet` | TEXT | no | no |  |
| `start_offset` | INTEGER | yes | no |  |
| `end_offset` | INTEGER | yes | no |  |
| `similarity_score` | FLOAT | yes | no |  |
| `rerank_score` | FLOAT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_message_id) -> chat_messages.id ON DELETE CASCADE`
  - `(chunk_id) -> document_chunks.id ON DELETE CASCADE`
  - `(document_id) -> documents.id ON DELETE CASCADE`
- Indexes:
  - `idx_citations_chunk: (chunk_id)`
  - `idx_citations_document: (document_id)`
  - `idx_citations_message: (chat_message_id)`

### `collection_access_grants`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `collection_id` | UUID | no | no |  |
| `grantee_type` | VARCHAR(32) | no | no |  |
| `grantee_value` | VARCHAR(255) | no | no |  |
| `granted_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE CASCADE`
  - `(granted_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_collection_access_grants: (collection_id, grantee_type, grantee_value)`
- Check constraints:
  - `ck_collection_access_grants_collection_access_grants_grantee_type_allowed: grantee_type IN ('role', 'member')`
- Indexes:
  - `idx_collection_access_grants_collection_id: (collection_id)`

### `collection_ai_response_policy_overrides`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `org_policy_id` | UUID | no | no |  |
| `collection_id` | UUID | no | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `citation_mode` | VARCHAR(32) | yes | no |  |
| `min_confidence_threshold` | FLOAT | yes | no |  |
| `no_answer_behavior` | VARCHAR(32) | yes | no |  |
| `grounded_verification_mode` | VARCHAR(32) | yes | no |  |
| `grounded_verification_threshold` | FLOAT | yes | no |  |
| `stale_source_behavior` | VARCHAR(32) | yes | no |  |
| `blocked_topics` | JSON | yes | no |  |
| `allowed_topics` | JSON | yes | no |  |
| `min_sources_required` | INTEGER | yes | no |  |
| `disclaimer_text` | TEXT | yes | no |  |
| `refusal_message` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE CASCADE`
  - `(org_policy_id) -> org_ai_response_policies.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_collection_ai_policy_org_collection: (org_policy_id, collection_id)`
- Check constraints:
  - `ck_collection_ai_response_policy_overrides_col_ai_policy_citation_mode_allowed: citation_mode IS NULL OR citation_mode IN ('required', 'recommended', 'disabled')`
  - `ck_collection_ai_response_policy_overrides_col_ai_policy_confidence_threshold_range: min_confidence_threshold IS NULL OR (min_confidence_threshold >= 0.0 AND min_confidence_threshold <= 1.0)`
  - `ck_collection_ai_response_policy_overrides_col_ai_policy_no_answer_behavior_allowed: no_answer_behavior IS NULL OR no_answer_behavior IN ('refuse', 'warn', 'allow')`
  - `ck_collection_ai_response_policy_overrides_col_ai_policy_stale_source_behavior_allowed: stale_source_behavior IS NULL OR stale_source_behavior IN ('warn', 'refuse', 'ignore')`
- Indexes:
  - `idx_col_ai_policy_collection: (collection_id)`
  - `idx_col_ai_policy_org: (org_policy_id)`

### `collection_documents`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `collection_id` | UUID | no | no | yes |
| `document_id` | UUID | no | no | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (collection_id, document_id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE CASCADE`
  - `(document_id) -> documents.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_collection_documents_pair: (collection_id, document_id)`
- Indexes:
  - `idx_collection_documents_collection_id: (collection_id)`
  - `idx_collection_documents_document_id: (document_id)`

### `collections`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `slug` | VARCHAR(120) | yes | no |  |
| `owner_id` | UUID | yes | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `description` | TEXT | yes | no |  |
| `access_policy` | VARCHAR(32) | no | app |  |
| `is_archived` | BOOLEAN | no | app |  |
| `is_dynamic` | BOOLEAN | no | app |  |
| `rule_schema` | JSON | yes | no |  |
| `last_rule_evaluated_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `review_status` | VARCHAR(32) | no | app |  |
| `review_owner_id` | UUID | yes | no |  |
| `review_due_date` | DATE | yes | no |  |
| `expiry_date` | DATE | yes | no |  |
| `trust_level` | VARCHAR(32) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE CASCADE`
  - `(review_owner_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_collections_slug: (slug)`
- Check constraints:
  - `ck_collections_collections_access_policy_allowed: access_policy IN ('org_wide', 'admin_only', 'selected_roles', 'selected_members')`
  - `ck_collections_collections_name_not_blank: length(trim(name)) >= 1`
- Indexes:
  - `idx_collections_is_dynamic: (organization_id, is_dynamic)`
  - `idx_collections_org_id: (organization_id)`
  - `idx_collections_owner_id: (owner_id)`

### `connector_account_links`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `provider_user_id` | VARCHAR(255) | no | no |  |
| `linked_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(organization_id, user_id) -> organization_members.organization_id, organization_members.user_id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_connector_account_links_account: (connection_id, provider_user_id)`
  - `uq_connector_account_links_user: (connection_id, user_id)`
- Indexes:
  - `idx_connector_account_links_member: (organization_id, user_id)`
  - `idx_connector_account_links_user: (user_id)`

### `connector_connections`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider_id` | UUID | no | no |  |
| `collection_id` | UUID | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `external_account_id` | VARCHAR(512) | yes | no |  |
| `display_name` | VARCHAR(255) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `auth_config` | JSON | no | app |  |
| `sync_cursor` | JSON | no | app |  |
| `last_sync_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `source_access_policy` | VARCHAR(16) | no | app+db |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(provider_id) -> connector_providers.id ON DELETE RESTRICT`
- Unique constraints:
  - `uq_connector_connections_org_provider_account_collection: (organization_id, provider_id, external_account_id, collection_id)`
- Check constraints:
  - `ck_connector_connections_connector_connections_status_allowed: status IN ('active', 'disabled', 'error', 'revoked')`
  - `ck_connector_connections_source_access_policy_allowed: source_access_policy IN ('record_only', 'enforced', 'open')`
- Indexes:
  - `idx_connector_connections_collection_id: (collection_id)`
  - `idx_connector_connections_org_provider: (organization_id, provider_id)`

### `connector_credentials`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `auth_type` | VARCHAR(32) | no | app |  |
| `status` | VARCHAR(32) | no | app |  |
| `version` | INTEGER | no | app |  |
| `is_current` | BOOLEAN | no | app |  |
| `encrypted_payload` | TEXT | no | no |  |
| `encryption_key_id` | VARCHAR(128) | no | no |  |
| `encryption_algorithm` | VARCHAR(64) | no | no |  |
| `secret_fingerprint` | VARCHAR(64) | no | no |  |
| `scopes` | JSON | no | app |  |
| `metadata` | JSON | no | app |  |
| `issued_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_refreshed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `revoked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_connector_credentials_connection_version: (connection_id, version)`
- Check constraints:
  - `ck_connector_credentials_connector_credentials_algorithm_not_blank: length(trim(encryption_algorithm)) >= 1`
  - `ck_connector_credentials_connector_credentials_auth_type_allowed: auth_type IN ('oauth2', 'api_token', 'service_account', 'basic')`
  - `ck_connector_credentials_connector_credentials_fingerprint_length: length(secret_fingerprint) = 64`
  - `ck_connector_credentials_connector_credentials_key_id_not_blank: length(trim(encryption_key_id)) >= 1`
  - `ck_connector_credentials_connector_credentials_status_allowed: status IN ('active', 'expired', 'revoked', 'error')`
  - `ck_connector_credentials_connector_credentials_version_positive: version >= 1`
- Indexes:
  - `idx_connector_credentials_current: (connection_id, is_current)`
  - `idx_connector_credentials_org_connection: (organization_id, connection_id)`
  - `idx_connector_credentials_status_expires: (status, expires_at)`

### `connector_oauth_states`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider_key` | VARCHAR(64) | no | no |  |
| `state_hash` | VARCHAR(64) | no | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `connection_id` | UUID | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `redirect_uri` | VARCHAR(2048) | no | no |  |
| `display_name` | VARCHAR(255) | yes | no |  |
| `external_account_id` | VARCHAR(512) | yes | no |  |
| `requested_scopes` | JSON | no | app |  |
| `config` | JSON | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `consumed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `failure_reason` | VARCHAR(255) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_connector_oauth_states_state_hash: (state_hash)`
- Check constraints:
  - `ck_connector_oauth_states_connector_oauth_states_connection_has_org: connection_id IS NULL OR organization_id IS NOT NULL`
  - `ck_connector_oauth_states_connector_oauth_states_state_hash_length: length(state_hash) = 64`
- Indexes:
  - `idx_connector_oauth_states_connection: (connection_id)`
  - `idx_connector_oauth_states_expires: (expires_at)`
  - `idx_connector_oauth_states_org_provider: (organization_id, provider_key)`

### `connector_permission_reviews`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `reviewed_by_user_id` | UUID | yes | no |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `permission_snapshot` | JSON | no | app |  |
| `scope_warnings` | JSON | no | app |  |
| `is_broad_scope` | BOOLEAN | no | app |  |
| `is_confirmed` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(reviewed_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_connector_permission_reviews_connection: (connection_id)`
- Indexes:
  - `idx_connector_permission_reviews_org: (organization_id)`

### `connector_providers`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `key` | VARCHAR(64) | no | no |  |
| `display_name` | VARCHAR(120) | no | no |  |
| `auth_type` | VARCHAR(32) | no | app |  |
| `capabilities` | JSON | no | app |  |
| `config_schema` | JSON | no | app |  |
| `rate_limits` | JSON | no | app |  |
| `export_formats` | JSON | no | app |  |
| `is_enabled` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Unique constraints:
  - `uq_connector_providers_key: (key)`
- Check constraints:
  - `ck_connector_providers_connector_providers_auth_type_allowed: auth_type IN ('none', 'oauth2', 'api_token', 'service_account', 'basic')`
  - `ck_connector_providers_connector_providers_key_not_blank: length(trim(key)) >= 1`

### `connector_sync_conflicts`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_item_id` | UUID | yes | no |  |
| `sync_run_id` | UUID | yes | no |  |
| `provider_item_id` | VARCHAR(1024) | no | no |  |
| `conflict_type` | VARCHAR(64) | no | app |  |
| `status` | VARCHAR(32) | no | app |  |
| `conflict_detail` | JSON | no | app |  |
| `resolved_by_user_id` | UUID | yes | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `resolution_strategy` | VARCHAR(64) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_item_id) -> external_items.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(resolved_by_user_id) -> users.id ON DELETE SET NULL`
  - `(sync_run_id) -> connector_sync_runs.id ON DELETE SET NULL`
- Check constraints:
  - `ck_connector_sync_conflicts_connector_sync_conflicts_status_allowed: status IN ('open', 'resolved', 'dismissed')`
  - `ck_connector_sync_conflicts_connector_sync_conflicts_type_allowed: conflict_type IN ('acl_changed', 'renamed', 'moved', 'permission_revoked')`
- Indexes:
  - `idx_connector_sync_conflicts_created: (organization_id, created_at)`
  - `idx_connector_sync_conflicts_external_item: (external_item_id)`
  - `idx_connector_sync_conflicts_org_conn_status: (organization_id, connection_id, status)`

### `connector_sync_jobs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_source_id` | UUID | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `schedule` | JSON | no | app |  |
| `cursor` | JSON | no | app |  |
| `last_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `next_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_full_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `deletions_held_run_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_source_id) -> external_sources.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_connector_sync_jobs_connector_sync_jobs_status_allowed: status IN ('active', 'paused', 'disabled')`
- Indexes:
  - `idx_connector_sync_jobs_connection_id: (connection_id)`
  - `idx_connector_sync_jobs_due: (status, next_run_at)`
  - `idx_connector_sync_jobs_org_status: (organization_id, status)`
  - `idx_connector_sync_jobs_source_id: (external_source_id)`

### `connector_sync_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `sync_job_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_source_id` | UUID | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `sync_version` | INTEGER | no | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `items_seen` | INTEGER | no | app |  |
| `items_upserted` | INTEGER | no | app |  |
| `items_deleted` | INTEGER | no | app |  |
| `cursor_before` | JSON | no | app |  |
| `cursor_after` | JSON | no | app |  |
| `trigger_type` | VARCHAR(32) | no | app |  |
| `celery_task_id` | VARCHAR(255) | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `error_details` | JSON | no | app |  |
| `checkpoint_cursor` | JSON | yes | no |  |
| `checkpoint_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `heartbeat_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `lease_owner` | VARCHAR(255) | yes | no |  |
| `pages_committed` | INTEGER | no | app+db |  |
| `last_progress_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `retry_count` | INTEGER | no | app+db |  |
| `deferral_count` | INTEGER | no | app+db |  |
| `resume_count` | INTEGER | no | app+db |  |
| `waiting_reason` | VARCHAR(32) | yes | no |  |
| `resume_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `paging_state` | JSON | yes | no |  |
| `items_skipped` | INTEGER | no | app+db |  |
| `deletions_held` | INTEGER | no | app+db |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_source_id) -> external_sources.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(sync_job_id) -> connector_sync_jobs.id ON DELETE CASCADE`
- Check constraints:
  - `ck_connector_sync_runs_connector_sync_runs_deleted_non_negative: items_deleted >= 0`
  - `ck_connector_sync_runs_connector_sync_runs_items_seen_non_negative: items_seen >= 0`
  - `ck_connector_sync_runs_connector_sync_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed', 'cancelled')`
  - `ck_connector_sync_runs_connector_sync_runs_upserted_non_negative: items_upserted >= 0`
- Indexes:
  - `idx_connector_sync_runs_connection_status: (connection_id, status)`
  - `idx_connector_sync_runs_job_created: (sync_job_id, created_at)`
  - `idx_connector_sync_runs_org_status: (organization_id, status)`

### `contact_submissions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `full_name` | VARCHAR(100) | no | no |  |
| `work_email` | VARCHAR(255) | no | no |  |
| `company` | VARCHAR(120) | no | no |  |
| `role_title` | VARCHAR(120) | no | no |  |
| `use_case` | VARCHAR(160) | no | no |  |
| `team_size` | VARCHAR(32) | no | no |  |
| `message` | TEXT | no | no |  |
| `consent_accepted` | BOOLEAN | no | no |  |
| `source` | VARCHAR(64) | no | no |  |
| `receiver_email` | VARCHAR(255) | yes | no |  |
| `email_status` | VARCHAR(32) | no | app |  |
| `email_provider` | VARCHAR(32) | yes | no |  |
| `provider_message_id` | VARCHAR(255) | yes | no |  |
| `email_error` | TEXT | yes | no |  |
| `request_id` | VARCHAR(128) | yes | no |  |
| `ip_address` | VARCHAR(128) | yes | no |  |
| `user_agent` | VARCHAR(512) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Check constraints:
  - `ck_contact_submissions_contact_submissions_email_status_allowed: email_status IN ('pending', 'sent', 'failed', 'skipped')`
- Indexes:
  - `idx_contact_submissions_created: (created_at)`
  - `idx_contact_submissions_email_status: (email_status, created_at)`
  - `idx_contact_submissions_work_email: (work_email)`

### `content_detectors`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `config` | JSON | no | app |  |
| `enabled` | BOOLEAN | no | app |  |
| `version` | INTEGER | no | app |  |
| `blocks_answers` | BOOLEAN | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_content_detectors_name: (organization_id, name)`
- Check constraints:
  - `ck_content_detectors_blocks_answers_is_topic: NOT blocks_answers OR kind = 'topic'`
  - `ck_content_detectors_kind_allowed: kind IN ('builtin_pii', 'regex', 'keywords', 'topic')`
  - `ck_content_detectors_version_positive: version >= 1`
- Indexes:
  - `idx_content_detectors_created_by: (created_by_id)`
  - `idx_content_detectors_updated_by: (updated_by_id)`
  - `uq_content_detectors_builtin: unique (organization_id)`

### `content_findings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `document_version_id` | UUID | yes | no |  |
| `detector_id` | UUID | no | no |  |
| `detector_version` | INTEGER | no | no |  |
| `match_count` | INTEGER | no | no |  |
| `confidence` | VARCHAR(8) | no | no |  |
| `locations` | JSON | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `over_shared` | BOOLEAN | no | app |  |
| `first_seen_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `reviewed_by_id` | UUID | yes | no |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(detector_id) -> content_detectors.id ON DELETE CASCADE`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(document_version_id) -> document_versions.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(reviewed_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_content_findings_document: (document_id, detector_id)`
- Check constraints:
  - `ck_content_findings_confidence_allowed: confidence IN ('low', 'medium', 'high')`
  - `ck_content_findings_match_count_not_negative: match_count >= 0`
  - `ck_content_findings_status_allowed: status IN ('open', 'accepted', 'remediated')`
- Indexes:
  - `idx_content_findings_detector: (detector_id)`
  - `idx_content_findings_org_seen: (organization_id, last_seen_at, id)`
  - `idx_content_findings_reviewer: (reviewed_by_id)`
  - `idx_content_findings_version: (document_version_id)`

### `custom_role_permissions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `custom_role_id` | UUID | no | no |  |
| `permission` | VARCHAR(64) | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(custom_role_id) -> custom_roles.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_custom_role_permissions_role_perm: (custom_role_id, permission)`
- Indexes:
  - `idx_custom_role_permissions_role_id: (custom_role_id)`

### `custom_roles`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(64) | no | no |  |
| `description` | TEXT | yes | no |  |
| `base_role` | VARCHAR(32) | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_custom_roles_org_name: (organization_id, name)`
- Indexes:
  - `idx_custom_roles_org_id: (organization_id)`

### `data_scan_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `detector_ids` | JSON | no | app |  |
| `scope` | VARCHAR(24) | no | app |  |
| `collection_ids` | JSON | no | app |  |
| `source_ids` | JSON | no | app |  |
| `action` | VARCHAR(24) | no | no |  |
| `min_findings` | INTEGER | no | app |  |
| `min_confidence` | VARCHAR(8) | no | app |  |
| `version` | INTEGER | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_data_scan_policies_name: (organization_id, name)`
- Check constraints:
  - `ck_data_scan_policies_action_allowed: action IN ('allow', 'warn', 'restrict_from_ai', 'quarantine', 'reject')`
  - `ck_data_scan_policies_min_confidence_allowed: min_confidence IN ('medium', 'high')`
  - `ck_data_scan_policies_min_findings_positive: min_findings >= 1`
  - `ck_data_scan_policies_scope_allowed: scope IN ('all', 'collections', 'connector_sources')`
  - `ck_data_scan_policies_version_positive: version >= 1`
- Indexes:
  - `idx_data_scan_policies_created_by: (created_by_id)`
  - `idx_data_scan_policies_updated_by: (updated_by_id)`

### `data_scan_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `trigger` | VARCHAR(24) | no | no |  |
| `idempotency_key` | VARCHAR(128) | no | no |  |
| `cursor_document_id` | UUID | yes | no |  |
| `restart_requested` | BOOLEAN | no | app |  |
| `documents_total` | INTEGER | no | app |  |
| `documents_scanned` | INTEGER | no | app |  |
| `documents_failed` | INTEGER | no | app |  |
| `attempt_document_id` | UUID | yes | no |  |
| `attempts` | INTEGER | no | app+db |  |
| `next_batch_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `requested_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(requested_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_data_scan_runs_key: (organization_id, idempotency_key)`
- Check constraints:
  - `ck_data_scan_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed')`
  - `ck_data_scan_runs_trigger_allowed: trigger IN ('manual', 'policy_changed', 'detector_changed')`
- Indexes:
  - `idx_data_scan_runs_requested_by: (requested_by_id)`
  - `uq_data_scan_runs_active: unique (organization_id)`

### `data_scope_assignments`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `label_id` | UUID | no | no |  |
| `collection_id` | UUID | yes | no |  |
| `external_source_id` | UUID | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE CASCADE`
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(external_source_id) -> external_sources.id ON DELETE CASCADE`
  - `(label_id) -> data_scope_labels.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_data_scope_assignments_collection: (collection_id, label_id)`
  - `uq_data_scope_assignments_source: (external_source_id, label_id)`
- Check constraints:
  - `ck_data_scope_assignments_data_scope_assignments_one_target: (collection_id IS NULL) <> (external_source_id IS NULL)`
- Indexes:
  - `idx_data_scope_assignments_created_by: (created_by_id)`
  - `idx_data_scope_assignments_label: (label_id)`
  - `idx_data_scope_assignments_org: (organization_id)`

### `data_scope_labels`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `scope_type` | VARCHAR(64) | no | no |  |
| `scope_value` | VARCHAR(255) | no | no |  |
| `display_name` | VARCHAR(255) | no | no |  |
| `is_active` | BOOLEAN | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_data_scope_labels_value: (organization_id, scope_type, scope_value)`
- Check constraints:
  - `ck_data_scope_labels_data_scope_labels_type_not_blank: length(trim(scope_type)) >= 1`
  - `ck_data_scope_labels_data_scope_labels_value_not_blank: length(trim(scope_value)) >= 1`
- Indexes:
  - `idx_data_scope_labels_created_by: (created_by_id)`
  - `idx_data_scope_labels_org_created: (organization_id, created_at, id)`

### `data_scope_metadata_rules`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `label_id` | UUID | no | no |  |
| `field_id` | UUID | no | no |  |
| `match_value` | VARCHAR(255) | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(field_id) -> metadata_fields.id ON DELETE CASCADE`
  - `(label_id) -> data_scope_labels.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_data_scope_metadata_rules_match: (field_id, match_value, label_id)`
- Check constraints:
  - `ck_data_scope_metadata_rules_data_scope_metadata_rules_value_not_blank: length(trim(match_value)) >= 1`
- Indexes:
  - `idx_data_scope_metadata_rules_label: (label_id)`
  - `idx_data_scope_metadata_rules_org: (organization_id)`

### `document_chunks`

RLS class: `pending`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `document_id` | UUID | no | no |  |
| `page_number` | INTEGER | yes | no |  |
| `chunk_index` | INTEGER | no | no |  |
| `text` | TEXT | no | no |  |
| `token_count` | INTEGER | no | no |  |
| `qdrant_point_id` | VARCHAR(128) | yes | no |  |
| `embedding_model` | VARCHAR(128) | no | no |  |
| `index_version` | VARCHAR(64) | no | app |  |
| `chunk_hash` | VARCHAR(64) | yes | no |  |
| `section_path` | VARCHAR(512) | yes | no |  |
| `language` | VARCHAR(32) | yes | no |  |
| `source_start_offset` | INTEGER | yes | no |  |
| `source_end_offset` | INTEGER | yes | no |  |
| `parent_chunk_id` | UUID | yes | no |  |
| `chunk_level` | INTEGER | yes | no |  |
| `child_count` | INTEGER | yes | no |  |
| `chunk_type` | VARCHAR(16) | no | app |  |
| `table_metadata` | JSON | yes | no |  |
| `source_regions` | JSON | yes | no |  |
| `text_search_vector` | TSVECTOR | yes | db |  |
| `organization_id` | UUID | yes | no |  |
| `fts_config` | VARCHAR(32) | yes | no |  |
| `fts_vector` | TSVECTOR | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(parent_chunk_id) -> document_chunks.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_document_chunks_document_id: (document_id, chunk_index, index_version)`
  - `uq_document_chunks_qdrant_point_id: (qdrant_point_id)`
- Check constraints:
  - `ck_document_chunks_document_chunks_child_count_non_negative: child_count IS NULL OR child_count >= 0`
  - `ck_document_chunks_document_chunks_chunk_index_non_negative: chunk_index >= 0`
  - `ck_document_chunks_document_chunks_chunk_level_non_negative: chunk_level IS NULL OR chunk_level >= 0`
  - `ck_document_chunks_document_chunks_chunk_type_allowed: chunk_type IN ('text', 'table', 'image')`
  - `ck_document_chunks_document_chunks_page_number_positive: page_number IS NULL OR page_number >= 1`
  - `ck_document_chunks_document_chunks_token_count_non_negative: token_count >= 0`
- Indexes:
  - `idx_chunks_chunk_level: (chunk_level)`
  - `idx_chunks_chunk_type: (chunk_type)`
  - `idx_chunks_document_id: (document_id)`
  - `idx_chunks_fts_vector: (fts_vector)`
  - `idx_chunks_org_document: (organization_id, document_id)`
  - `idx_chunks_parent_chunk_id: (parent_chunk_id)`
  - `idx_chunks_qdrant_point_id: (qdrant_point_id)`

### `document_link_keys`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `role` | VARCHAR(8) | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `key_hash` | VARCHAR(64) | no | no |  |
| `label` | VARCHAR(64) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_link_keys: (document_id, role, kind, key_hash)`
- Check constraints:
  - `ck_document_link_keys_document_link_keys_kind_allowed: kind IN ('title', 'family', 'filename', 'identifier', 'url', 'start')`
  - `ck_document_link_keys_document_link_keys_role_allowed: role IN ('name', 'mention')`
- Indexes:
  - `idx_document_link_keys_lookup: (organization_id, key_hash, role)`

### `document_metadata`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `document_id` | UUID | no | no |  |
| `field_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `value_text` | TEXT | yes | no |  |
| `value_json` | JSON | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(field_id) -> metadata_fields.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_metadata_doc_field: (document_id, field_id)`
- Indexes:
  - `idx_document_metadata_doc: (document_id)`
  - `idx_document_metadata_field: (field_id)`
  - `idx_document_metadata_org: (organization_id)`

### `document_pages`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `document_id` | UUID | no | no |  |
| `page_number` | INTEGER | no | no |  |
| `text` | TEXT | no | no |  |
| `char_count` | INTEGER | no | no |  |
| `ocr_confidence` | FLOAT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_pages_document_id: (document_id, page_number)`
- Check constraints:
  - `ck_document_pages_document_pages_char_count_non_negative: char_count >= 0`
  - `ck_document_pages_document_pages_page_number_positive: page_number >= 1`
- Indexes:
  - `idx_document_pages_document_id: (document_id)`

### `document_processing_stages`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `run_id` | VARCHAR(255) | no | no |  |
| `stage` | VARCHAR(32) | no | no |  |
| `status` | VARCHAR(16) | no | app+db |  |
| `attempt` | INTEGER | no | app+db |  |
| `owner_task_id` | VARCHAR(255) | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `heartbeat_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `finished_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `artifact_ref` | VARCHAR(512) | yes | no |  |
| `metrics` | JSON | no | app |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_processing_stages_run_stage: (document_id, run_id, stage)`
- Check constraints:
  - `ck_document_processing_stages_status_allowed: status IN ('pending', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_document_processing_stages_org_created: (organization_id, created_at)`

### `document_references`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `source_document_id` | UUID | no | no |  |
| `target_document_id` | UUID | no | no |  |
| `match_kind` | VARCHAR(24) | no | no |  |
| `mention_hash` | VARCHAR(64) | no | no |  |
| `anchor` | VARCHAR(200) | yes | no |  |
| `page_number` | INTEGER | yes | no |  |
| `chunk_id` | UUID | yes | no |  |
| `confidence` | FLOAT | no | no |  |
| `intent` | VARCHAR(16) | yes | no |  |
| `candidate_count` | INTEGER | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `reviewer_id` | UUID | yes | no |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(reviewer_id) -> users.id ON DELETE SET NULL`
  - `(source_document_id) -> documents.id ON DELETE CASCADE`
  - `(target_document_id) -> documents.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_references_mention: (source_document_id, target_document_id, mention_hash)`
- Check constraints:
  - `ck_document_references_document_references_confidence_range: confidence >= 0 AND confidence <= 1`
  - `ck_document_references_document_references_kind_allowed: match_kind IN ('url', 'filename', 'exact_title', 'normalized_title', 'identifier', 'utility')`
  - `ck_document_references_document_references_page_positive: page_number IS NULL OR page_number >= 1`
  - `ck_document_references_document_references_status_allowed: status IN ('resolved', 'pending', 'approved', 'rejected')`
- Indexes:
  - `idx_document_references_org_status: (organization_id, status, created_at)`
  - `idx_document_references_reviewer: (reviewer_id)`
  - `idx_document_references_source: (source_document_id)`
  - `idx_document_references_target: (target_document_id)`

### `document_relations`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `relation_type` | VARCHAR(32) | no | no |  |
| `from_document_id` | UUID | no | no |  |
| `to_document_id` | UUID | no | no |  |
| `source` | VARCHAR(16) | no | no |  |
| `confidence` | FLOAT | no | no |  |
| `properties` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(from_document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(to_document_id) -> documents.id ON DELETE CASCADE`
- Check constraints:
  - `ck_document_relations_document_relations_confidence_range: confidence >= 0 AND confidence <= 1`
  - `ck_document_relations_document_relations_two_documents: from_document_id <> to_document_id`
- Indexes:
  - `idx_document_relations_from: (from_document_id)`
  - `idx_document_relations_org_type: (organization_id, relation_type)`
  - `idx_document_relations_to: (to_document_id)`

### `document_stage_artifacts`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `run_id` | VARCHAR(255) | no | no |  |
| `stage` | VARCHAR(32) | no | no |  |
| `part` | INTEGER | no | no |  |
| `content` | BYTEA | no | no |  |
| `content_bytes` | INTEGER | no | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_stage_artifacts_run_stage_part: (document_id, run_id, stage, part)`
- Indexes:
  - `idx_document_stage_artifacts_org_created: (organization_id, created_at)`

### `document_versions`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `document_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `change_reason` | VARCHAR(32) | no | no |  |
| `content_hash` | VARCHAR(128) | yes | no |  |
| `extraction_hash` | VARCHAR(128) | yes | no |  |
| `chunking_profile_id` | UUID | yes | no |  |
| `chunking_profile_snapshot` | JSON | yes | no |  |
| `embedding_model` | VARCHAR(128) | yes | no |  |
| `embedding_vector_dimension` | INTEGER | yes | no |  |
| `index_version` | VARCHAR(64) | yes | no |  |
| `filename` | VARCHAR(512) | no | no |  |
| `page_count` | INTEGER | yes | no |  |
| `chunk_count` | INTEGER | yes | no |  |
| `status` | VARCHAR(32) | no | no |  |
| `indexed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `is_current` | BOOLEAN | no | app |  |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_document_versions_document_version: (document_id, version_number)`
- Check constraints:
  - `ck_document_versions_document_versions_change_reason_allowed: change_reason IN ('initial_upload', 'content_update', 'metadata_update', 'connector_sync', 'reindex', 'tombstone')`
  - `ck_document_versions_document_versions_version_number_positive: version_number >= 1`
- Indexes:
  - `idx_document_versions_document_current: (document_id, is_current)`
  - `idx_document_versions_document_id: (document_id)`
  - `idx_document_versions_org_id: (organization_id)`
  - `idx_document_versions_org_indexed: (organization_id, indexed_at)`

### `documents`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `uploaded_by_user_id` | UUID | yes | no |  |
| `filename` | VARCHAR(512) | no | no |  |
| `file_type` | VARCHAR(16) | no | no |  |
| `storage_bucket` | VARCHAR(255) | no | no |  |
| `storage_object_key` | VARCHAR(1024) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `page_count` | INTEGER | yes | no |  |
| `chunk_count` | INTEGER | yes | no |  |
| `checksum` | VARCHAR(128) | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `processing_task_id` | VARCHAR(255) | yes | no |  |
| `processing_started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `processing_reap_count` | INTEGER | no | app+db |  |
| `source` | VARCHAR(512) | yes | no |  |
| `language` | VARCHAR(32) | yes | no |  |
| `language_confidence` | FLOAT | yes | no |  |
| `language_source` | VARCHAR(32) | yes | no |  |
| `retention_class` | VARCHAR(64) | yes | no |  |
| `notes` | TEXT | yes | no |  |
| `tags` | TEXT | yes | no |  |
| `deletion_requested_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `deletion_hold_reason` | TEXT | yes | no |  |
| `duplicate_of_document_id` | UUID | yes | no |  |
| `security_scan_result` | JSON | yes | no |  |
| `dlp_scan_result` | JSON | yes | no |  |
| `restricted_from_ai` | BOOLEAN | no | app+db |  |
| `data_scanned_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `chunking_strategy` | VARCHAR(64) | yes | no |  |
| `chunking_profile_version` | VARCHAR(32) | yes | no |  |
| `chunking_config_snapshot` | JSON | yes | no |  |
| `ocr_languages_override` | VARCHAR(255) | yes | no |  |
| `ocr_quality_snapshot` | JSON | yes | no |  |
| `extraction_snapshot` | JSON | yes | no |  |
| `embedding_provider_type` | VARCHAR(32) | yes | no |  |
| `embedding_vector_dimension` | INTEGER | yes | no |  |
| `graph_extraction_status` | VARCHAR(16) | no | app |  |
| `graph_extraction_run_id` | UUID | yes | no |  |
| `graph_relations_status` | VARCHAR(16) | yes | no |  |
| `reference_links` | JSON | yes | no |  |
| `ocr_quality_status` | VARCHAR(32) | yes | no |  |
| `ocr_avg_confidence` | FLOAT | yes | no |  |
| `ingestion_source` | VARCHAR(32) | yes | no |  |
| `connector_external_item_id` | UUID | yes | no |  |
| `trust_status` | VARCHAR(32) | no | app |  |
| `review_status` | VARCHAR(32) | no | app |  |
| `review_owner_id` | UUID | yes | no |  |
| `review_due_date` | DATE | yes | no |  |
| `expiry_date` | DATE | yes | no |  |
| `trust_level` | VARCHAR(32) | yes | no |  |
| `quality_state` | VARCHAR(32) | yes | no |  |
| `quality_notes` | TEXT | yes | no |  |
| `version_label` | VARCHAR(32) | yes | no |  |
| `superseded_by_document_id` | UUID | yes | no |  |
| `review_date` | DATE | yes | no |  |
| `effective_date` | DATE | yes | no |  |
| `trusted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `trusted_by_id` | UUID | yes | no |  |
| `stale_after_days` | INTEGER | yes | no |  |
| `current_version_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connector_external_item_id) -> external_items.id ON DELETE SET NULL`
  - `(current_version_id) -> document_versions.id ON DELETE SET NULL`
  - `(duplicate_of_document_id) -> documents.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(review_owner_id) -> users.id ON DELETE SET NULL`
  - `(superseded_by_document_id) -> documents.id ON DELETE SET NULL`
  - `(trusted_by_id) -> users.id ON DELETE SET NULL`
  - `(uploaded_by_user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_documents_documents_chunk_count_non_negative: chunk_count IS NULL OR chunk_count >= 0`
  - `ck_documents_documents_file_type_allowed: file_type IN ('pdf', 'txt', 'docx')`
  - `ck_documents_documents_graph_extraction_status_allowed: graph_extraction_status IN ('pending', 'extracting', 'completed', 'failed', 'skipped')`
  - `ck_documents_documents_ingestion_source_allowed: ingestion_source IS NULL OR ingestion_source IN ('upload', 'connector')`
  - `ck_documents_documents_language_source_allowed: language_source IS NULL OR language_source IN ('upload_provided', 'auto_detected', 'admin_override')`
  - `ck_documents_documents_ocr_quality_status_allowed: ocr_quality_status IS NULL OR ocr_quality_status IN ('high', 'medium', 'low', 'failed', 'not_required')`
  - `ck_documents_documents_page_count_non_negative: page_count IS NULL OR page_count >= 0`
  - `ck_documents_documents_quality_state_allowed: quality_state IS NULL OR quality_state IN ('draft', 'verified', 'reviewed', 'unreviewed', 'stale', 'expired', 'deprecated', 'archived')`
  - `ck_documents_documents_status_allowed: status IN ('uploaded', 'processing', 'indexed', 'failed', 'quarantined', 'blocked', 'delete_requested', 'deleting', 'deleted', 'retained_by_policy', 'pending_scan', 'infected', 'extraction_failed', 'ocr_applied', 'skipped', 'unsupported')`
  - `ck_documents_documents_trust_status_allowed: trust_status IN ('draft', 'current', 'verified', 'stale', 'deprecated', 'superseded', 'expired')`
- Indexes:
  - `idx_documents_ai_restricted: (organization_id, id)`
  - `idx_documents_connector_external_item: (connector_external_item_id)`
  - `idx_documents_current_version_id: (current_version_id)`
  - `idx_documents_duplicate_of: (duplicate_of_document_id)`
  - `idx_documents_org_created: (organization_id, created_at DESC, id DESC)`
  - `idx_documents_org_quality_state: (organization_id, quality_state)`
  - `idx_documents_org_review_date: (organization_id, review_date)`
  - `idx_documents_org_status: (organization_id, status)`
  - `idx_documents_org_trust_status: (organization_id, trust_status)`
  - `idx_documents_processing_started: (processing_started_at)`
  - `idx_documents_uploaded_by: (uploaded_by_user_id)`

### `email_delivery_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `event_type` | VARCHAR(64) | no | no |  |
| `recipient_email` | VARCHAR(255) | no | no |  |
| `subject` | VARCHAR(512) | no | no |  |
| `provider` | VARCHAR(32) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `provider_message_id` | VARCHAR(255) | yes | no |  |
| `error_detail` | TEXT | yes | no |  |
| `attempt_count` | INTEGER | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_email_delivery_logs_email_delivery_logs_event_type_allowed: event_type IN ('invite_received', 'upload_failed', 'upload_indexed', 'connector_sync_failed', 'billing_warning', 'quota_warning', 'security_alert', 'onboarding_reminder', 'email_verification', 'password_reset', 'automation_result', 'invitation_accepted', 'account_welcome', 'password_changed', 'role_changed', 'account_deactivated', 'account_reactivated', 'member_removed', 'account_deleted', 'account_locked', 'mfa_changed', 'email_changed', 'api_key_created')`
  - `ck_email_delivery_logs_email_delivery_logs_status_allowed: status IN ('queued', 'sent', 'failed', 'bounced', 'unsubscribed')`
- Indexes:
  - `idx_email_delivery_org_created: (organization_id, created_at)`
  - `idx_email_delivery_status: (status, created_at)`
  - `idx_email_delivery_user_event: (user_id, event_type)`

### `evaluation_calibration_examples`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `question` | TEXT | no | no |  |
| `answer` | TEXT | no | no |  |
| `expected_answer` | TEXT | yes | no |  |
| `context` | JSON | no | app |  |
| `human_scores` | JSON | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_evaluation_calibration_examples_created_by: (created_by_id)`
  - `idx_evaluation_calibration_examples_org: (organization_id)`

### `evaluation_dataset_versions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `evaluation_set_id` | UUID | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `question_count` | INTEGER | no | app |  |
| `published_by_id` | UUID | yes | no |  |
| `published_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `snapshot` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(published_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_evaluation_dataset_versions_set_version: (evaluation_set_id, version_number)`
- Indexes:
  - `idx_eval_dataset_versions_set_id: (evaluation_set_id)`

### `evaluation_item_reviews`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `evaluation_run_id` | UUID | no | no |  |
| `run_item_id` | UUID | no | no |  |
| `metric` | VARCHAR(32) | no | no |  |
| `judge_score` | FLOAT | yes | no |  |
| `override_score` | FLOAT | no | no |  |
| `reason` | VARCHAR(500) | no | no |  |
| `reviewer_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(reviewer_id) -> users.id ON DELETE SET NULL`
  - `(run_item_id) -> evaluation_run_items.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_evaluation_item_reviews_item_metric: (run_item_id, metric)`
- Check constraints:
  - `ck_evaluation_item_reviews_evaluation_item_reviews_score_range: override_score >= 0 AND override_score <= 1`
- Indexes:
  - `idx_evaluation_item_reviews_org: (organization_id)`
  - `idx_evaluation_item_reviews_reviewer: (reviewer_id)`
  - `idx_evaluation_item_reviews_run: (evaluation_run_id)`

### `evaluation_judge_cache`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `cache_digest` | VARCHAR(64) | no | no |  |
| `metric` | VARCHAR(32) | no | no |  |
| `rubric_version` | VARCHAR(32) | no | no |  |
| `judge_model` | VARCHAR(128) | no | no |  |
| `verdict` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_evaluation_judge_cache_key: (organization_id, cache_digest)`
- Indexes:
  - `idx_evaluation_judge_cache_created: (created_at)`

### `evaluation_judge_calibrations`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `config_digest` | VARCHAR(64) | no | no |  |
| `judge_provider` | VARCHAR(64) | no | no |  |
| `judge_model` | VARCHAR(128) | no | no |  |
| `prompt_version` | VARCHAR(64) | no | no |  |
| `example_count` | INTEGER | no | app |  |
| `agreement` | JSON | no | app |  |
| `computed_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_evaluation_judge_calibrations_config: (organization_id, config_digest)`

### `evaluation_questions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `evaluation_set_id` | UUID | no | no |  |
| `question` | TEXT | no | no |  |
| `expected_answer` | TEXT | yes | no |  |
| `expected_document_id` | UUID | yes | no |  |
| `expected_page_number` | INTEGER | yes | no |  |
| `difficulty` | VARCHAR(16) | yes | no |  |
| `owner_id` | UUID | yes | no |  |
| `metadata` | JSON | no | app |  |
| `question_language` | VARCHAR(8) | yes | no |  |
| `expected_answer_language` | VARCHAR(8) | yes | no |  |
| `source_language` | VARCHAR(8) | yes | no |  |
| `translation_notes` | TEXT | yes | no |  |
| `expected_sources` | JSON | yes | no |  |
| `expected_behavior` | VARCHAR(16) | yes | no |  |
| `required_facts` | JSON | yes | no |  |
| `forbidden_content` | JSON | yes | no |  |
| `weight` | FLOAT | yes | no |  |
| `split` | VARCHAR(8) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(expected_document_id) -> documents.id ON DELETE SET NULL`
  - `(owner_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_evaluation_questions_expected_behavior_allowed: expected_behavior IS NULL OR expected_behavior IN ('answer', 'refuse', 'clarify')`
  - `ck_evaluation_questions_split_allowed: split IS NULL OR split IN ('dev', 'test')`
  - `ck_evaluation_questions_weight_positive: weight IS NULL OR weight > 0`
- Indexes:
  - `idx_evaluation_questions_set_id: (evaluation_set_id)`

### `evaluation_reference_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `evaluation_set_id` | UUID | no | no |  |
| `run_id` | UUID | no | no |  |
| `pinned_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(pinned_by_id) -> users.id ON DELETE SET NULL`
  - `(run_id) -> evaluation_runs.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_evaluation_reference_runs_set: (organization_id, evaluation_set_id)`
- Indexes:
  - `idx_evaluation_reference_runs_pinned_by: (pinned_by_id)`
  - `idx_evaluation_reference_runs_run: (run_id)`
  - `idx_evaluation_reference_runs_set: (evaluation_set_id)`

### `evaluation_results`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `evaluation_run_id` | UUID | no | no |  |
| `evaluation_question_id` | UUID | no | no |  |
| `generated_answer` | TEXT | yes | no |  |
| `retrieval_score` | FLOAT | yes | no |  |
| `faithfulness_score` | FLOAT | yes | no |  |
| `citation_accuracy_score` | FLOAT | yes | no |  |
| `answer_relevance_score` | FLOAT | yes | no |  |
| `latency_ms` | INTEGER | yes | no |  |
| `details` | JSON | no | app |  |
| `detected_answer_language` | VARCHAR(8) | yes | no |  |
| `language_match_score` | FLOAT | yes | no |  |
| `organization_id` | UUID | yes | no |  |
| `run_item_id` | UUID | yes | no |  |
| `target_index` | INTEGER | no | app+db |  |
| `trial` | INTEGER | no | app+db |  |
| `input_tokens` | BIGINT | yes | no |  |
| `output_tokens` | BIGINT | yes | no |  |
| `cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `judge_model` | VARCHAR(128) | yes | no |  |
| `judge_prompt_version` | VARCHAR(64) | yes | no |  |
| `judge_error_code` | VARCHAR(64) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_question_id) -> evaluation_questions.id ON DELETE CASCADE`
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(run_item_id) -> evaluation_run_items.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_evaluation_results_run_item_id: (run_item_id)`
- Indexes:
  - `idx_evaluation_results_org: (organization_id)`
  - `idx_evaluation_results_question: (evaluation_question_id)`
  - `idx_evaluation_results_run_id: (evaluation_run_id)`

### `evaluation_run_items`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `evaluation_run_id` | UUID | no | no |  |
| `evaluation_question_id` | UUID | no | no |  |
| `target_index` | INTEGER | no | app+db |  |
| `trial` | INTEGER | no | app+db |  |
| `question_hash` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(16) | no | app+db |  |
| `attempt` | INTEGER | no | app+db |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_question_id) -> evaluation_questions.id ON DELETE CASCADE`
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_evaluation_run_items_slot: (evaluation_run_id, target_index, evaluation_question_id, trial)`
- Check constraints:
  - `ck_evaluation_run_items_evaluation_run_items_status_allowed: status IN ('pending', 'running', 'scored', 'errored', 'skipped')`
  - `ck_evaluation_run_items_run_items_counters_non_negative: target_index >= 0 AND trial >= 0 AND attempt >= 0`
- Indexes:
  - `idx_evaluation_run_items_org: (organization_id)`
  - `idx_evaluation_run_items_question: (evaluation_question_id)`
  - `idx_evaluation_run_items_run_status: (evaluation_run_id, status)`

### `evaluation_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `evaluation_set_id` | UUID | no | no |  |
| `organization_id` | UUID | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `config` | JSON | no | app |  |
| `prompt_template_version_id` | UUID | yes | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `model_profile_key` | VARCHAR(64) | yes | no |  |
| `provider_type` | VARCHAR(64) | yes | no |  |
| `provider_profile` | VARCHAR(32) | yes | no |  |
| `dataset_version_id` | UUID | yes | no |  |
| `executor` | VARCHAR(64) | yes | no |  |
| `outcome` | VARCHAR(32) | yes | no |  |
| `summary` | JSON | yes | no |  |
| `items_total` | INTEGER | no | app+db |  |
| `items_done` | INTEGER | no | app+db |  |
| `items_errored` | INTEGER | no | app+db |  |
| `total_input_tokens` | BIGINT | yes | no |  |
| `total_output_tokens` | BIGINT | yes | no |  |
| `total_cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `triggered_by` | VARCHAR(32) | no | app+db |  |
| `idempotency_key` | VARCHAR(128) | yes | no |  |
| `config_hash` | VARCHAR(64) | yes | no |  |
| `fingerprint` | JSON | yes | no |  |
| `heartbeat_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `cancel_requested_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `parent_run_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(dataset_version_id) -> evaluation_dataset_versions.id ON DELETE SET NULL`
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(parent_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(prompt_template_version_id) -> prompt_template_versions.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_evaluation_runs_org_idempotency_key: (organization_id, idempotency_key)`
- Check constraints:
  - `ck_evaluation_runs_evaluation_runs_counters_non_negative: items_total >= 0 AND items_done >= 0 AND items_errored >= 0`
  - `ck_evaluation_runs_evaluation_runs_outcome_allowed: outcome IS NULL OR outcome IN ('passed', 'completed_with_errors', 'failed', 'cancelled', 'budget_exceeded')`
  - `ck_evaluation_runs_evaluation_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed', 'cancelling', 'cancelled')`
  - `ck_evaluation_runs_evaluation_runs_triggered_by_allowed: triggered_by IN ('user', 'service_account', 'schedule', 'ci')`
- Indexes:
  - `idx_eval_runs_org: (organization_id, created_at)`
  - `idx_eval_runs_set: (evaluation_set_id, created_at)`
  - `idx_evaluation_runs_dataset_version: (dataset_version_id)`
  - `idx_evaluation_runs_parent: (parent_run_id)`
  - `idx_evaluation_runs_prompt_template_version: (prompt_template_version_id)`
  - `idx_evaluation_runs_provider_profile: (provider_profile)`

### `evaluation_schedules`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `evaluation_set_id` | UUID | no | no |  |
| `owner_id` | UUID | yes | no |  |
| `name` | VARCHAR(120) | no | no |  |
| `config` | JSON | no | app |  |
| `cron` | VARCHAR(100) | no | no |  |
| `timezone` | VARCHAR(64) | no | app |  |
| `enabled` | BOOLEAN | no | app |  |
| `disabled_reason` | VARCHAR(64) | yes | no |  |
| `next_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_run_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_run_id` | UUID | yes | no |  |
| `last_error_code` | VARCHAR(64) | yes | no |  |
| `notify_run_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_set_id) -> evaluation_sets.id ON DELETE CASCADE`
  - `(last_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(notify_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE SET NULL`
- Indexes:
  - `idx_evaluation_schedules_due: (enabled, next_run_at)`
  - `idx_evaluation_schedules_last_run: (last_run_id)`
  - `idx_evaluation_schedules_notify: (notify_run_id)`
  - `idx_evaluation_schedules_org: (organization_id, id)`
  - `idx_evaluation_schedules_owner: (owner_id)`
  - `idx_evaluation_schedules_set: (evaluation_set_id)`

### `evaluation_sets`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `version` | INTEGER | no | app |  |
| `owner_id` | UUID | yes | no |  |
| `scope` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE SET NULL`
- Indexes:
  - `idx_evaluation_sets_organization_id: (organization_id)`

### `external_group_members`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `group_id` | UUID | no | no |  |
| `member_id` | UUID | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(group_id) -> external_principals.id ON DELETE CASCADE`
  - `(member_id) -> external_principals.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_group_members_member: (group_id, member_id)`
- Indexes:
  - `idx_external_group_members_member: (member_id)`
  - `idx_external_group_members_org: (organization_id)`

### `external_item_access`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_item_id` | UUID | no | no |  |
| `mode` | VARCHAR(32) | no | no |  |
| `access_hash` | VARCHAR(64) | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_item_id) -> external_items.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_item_access_item: (external_item_id)`
- Check constraints:
  - `ck_external_item_access_mode_allowed: mode IN ('public_in_source', 'restricted', 'unknown')`
- Indexes:
  - `idx_external_item_access_connection: (connection_id, mode)`
  - `idx_external_item_access_org: (organization_id)`

### `external_item_readers`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `external_item_id` | UUID | no | no |  |
| `principal_id` | UUID | no | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(external_item_id) -> external_items.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(principal_id) -> external_principals.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_item_readers_item: (external_item_id, principal_id)`
- Indexes:
  - `idx_external_item_readers_org: (organization_id)`
  - `idx_external_item_readers_principal: (principal_id)`

### `external_item_tombstones`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_source_id` | UUID | yes | no |  |
| `sync_run_id` | UUID | yes | no |  |
| `provider_item_id` | VARCHAR(1024) | no | no |  |
| `item_type` | VARCHAR(32) | yes | no |  |
| `source_url` | VARCHAR(2048) | yes | no |  |
| `tombstoned_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `last_seen_sync_version` | INTEGER | yes | no |  |
| `reason` | VARCHAR(255) | yes | no |  |
| `metadata` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_source_id) -> external_sources.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(sync_run_id) -> connector_sync_runs.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_external_item_tombstones_org_connection_provider_item: (organization_id, connection_id, provider_item_id)`
- Check constraints:
  - `ck_external_item_tombstones_external_item_tombstones_item_type_allowed: item_type IS NULL OR item_type IN ('issue', 'wiki_page', 'cloud_file', 'folder', 'comment', 'attachment', 'thread', 'record')`
- Indexes:
  - `idx_external_item_tombstones_org: (organization_id, tombstoned_at)`
  - `idx_external_item_tombstones_source: (external_source_id)`

### `external_items`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `external_source_id` | UUID | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `provider_item_id` | VARCHAR(1024) | no | no |  |
| `provider_parent_id` | VARCHAR(1024) | yes | no |  |
| `root_provider_item_id` | VARCHAR(1024) | yes | no |  |
| `item_type` | VARCHAR(32) | no | app |  |
| `title` | VARCHAR(1024) | no | no |  |
| `source_url` | VARCHAR(2048) | no | no |  |
| `content_hash` | VARCHAR(64) | no | no |  |
| `source_updated_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `sync_version` | INTEGER | no | app |  |
| `mime_type` | VARCHAR(255) | yes | no |  |
| `visibility` | VARCHAR(32) | no | app |  |
| `acl_hash` | VARCHAR(128) | yes | no |  |
| `metadata` | JSON | no | app |  |
| `permissions` | JSON | no | app |  |
| `ingest_pending_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `ingest_attempts` | INTEGER | no | app+db |  |
| `deleted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_seen_sync_run_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(external_source_id) -> external_sources.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_items_org_connection_provider_item: (organization_id, connection_id, provider_item_id)`
- Check constraints:
  - `ck_external_items_external_items_content_hash_length: length(content_hash) = 64`
  - `ck_external_items_external_items_id_not_blank: length(trim(provider_item_id)) >= 1`
  - `ck_external_items_external_items_item_type_allowed: item_type IN ('issue', 'wiki_page', 'cloud_file', 'folder', 'comment', 'attachment', 'thread', 'record')`
  - `ck_external_items_external_items_sync_version_positive: sync_version >= 1`
  - `ck_external_items_external_items_url_not_blank: length(trim(source_url)) >= 1`
  - `ck_external_items_external_items_visibility_allowed: visibility IN ('org_wide', 'collection', 'restricted')`
- Indexes:
  - `idx_external_items_collection_id: (collection_id)`
  - `idx_external_items_connection: (connection_id)`
  - `idx_external_items_hash: (organization_id, content_hash)`
  - `idx_external_items_ingest_pending: (connection_id, id)`
  - `idx_external_items_org_type: (organization_id, item_type)`
  - `idx_external_items_parent: (organization_id, provider_parent_id)`
  - `idx_external_items_source: (external_source_id)`

### `external_principals`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `kind` | VARCHAR(16) | no | no |  |
| `provider_id` | VARCHAR(255) | no | no |  |
| `email` | VARCHAR(320) | yes | no |  |
| `members_synced_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_principals_provider_id: (connection_id, kind, provider_id)`
- Check constraints:
  - `ck_external_principals_kind_allowed: kind IN ('user', 'group')`
- Indexes:
  - `idx_external_principals_org_email: (organization_id, email)`

### `external_sources`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connection_id` | UUID | no | no |  |
| `collection_id` | UUID | yes | no |  |
| `provider_source_id` | VARCHAR(1024) | no | no |  |
| `source_type` | VARCHAR(64) | no | no |  |
| `name` | VARCHAR(512) | no | no |  |
| `source_url` | VARCHAR(2048) | yes | no |  |
| `sync_cursor` | JSON | no | app |  |
| `config` | JSON | no | app |  |
| `permissions` | JSON | no | app |  |
| `is_enabled` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_external_sources_org_connection_provider_source: (organization_id, connection_id, provider_source_id)`
- Indexes:
  - `idx_external_sources_collection_id: (collection_id)`
  - `idx_external_sources_org_connection: (organization_id, connection_id)`

### `failed_job_audit_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `failed_job_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `action` | VARCHAR(64) | no | no |  |
| `performed_by_id` | UUID | yes | no |  |
| `note` | VARCHAR(1000) | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(failed_job_id) -> failed_jobs.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(performed_by_id) -> users.id ON DELETE SET NULL`
- Indexes:
  - `idx_failed_job_audit_logs_job_id: (failed_job_id)`
  - `idx_failed_job_audit_logs_org_created: (organization_id, created_at)`

### `failed_jobs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `task_id` | VARCHAR(255) | no | no |  |
| `task_name` | VARCHAR(255) | no | no |  |
| `job_type` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `queue_name` | VARCHAR(128) | yes | no |  |
| `error_code` | VARCHAR(128) | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `attempt_count` | INTEGER | no | app |  |
| `is_retryable` | BOOLEAN | no | app |  |
| `entity_type` | VARCHAR(64) | yes | no |  |
| `entity_id` | UUID | yes | no |  |
| `metadata` | JSON | no | app |  |
| `last_attempted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_failed_jobs_failed_jobs_attempt_count_non_negative: attempt_count >= 0`
- Indexes:
  - `idx_failed_jobs_org_created: (organization_id, created_at)`
  - `idx_failed_jobs_org_status: (organization_id, status)`
  - `idx_failed_jobs_task_id: (task_id)`

### `feature_permissions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `role_name` | VARCHAR(64) | no | no |  |
| `feature_key` | VARCHAR(128) | no | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `is_enabled` | BOOLEAN | no | app |  |
| `source` | VARCHAR(64) | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_feature_permissions_role_feature_action: (role_name, feature_key, action)`
- Check constraints:
  - `ck_feature_permissions_feature_permissions_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
- Indexes:
  - `idx_feature_permissions_action: (action)`
  - `idx_feature_permissions_feature_key: (feature_key)`
  - `idx_feature_permissions_role_name: (role_name)`

### `feedback_review_items`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `feedback_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `severity` | VARCHAR(16) | no | app |  |
| `reviewer_id` | UUID | yes | no |  |
| `reviewer_notes` | TEXT | yes | no |  |
| `linked_eval_question_id` | UUID | yes | no |  |
| `linked_document_id` | UUID | yes | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(feedback_id) -> message_feedback.id ON DELETE CASCADE`
  - `(linked_document_id) -> documents.id ON DELETE SET NULL`
  - `(linked_eval_question_id) -> evaluation_questions.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(reviewer_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_feedback_review_feedback: (feedback_id)`
- Check constraints:
  - `ck_feedback_review_items_feedback_review_items_severity_allowed: severity IN ('low', 'medium', 'high')`
  - `ck_feedback_review_items_feedback_review_items_status_allowed: status IN ('new', 'triaged', 'accepted', 'rejected', 'needs_document_update', 'needs_prompt_retrieval_fix', 'converted_to_evaluation', 'resolved', 'needs_document', 'eval_created', 'fixed', 'duplicate')`
- Indexes:
  - `idx_feedback_review_org_created: (organization_id, created_at)`
  - `idx_feedback_review_org_status: (organization_id, status, created_at)`

### `incident_notes`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `incident_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `note` | TEXT | no | no |  |
| `status_change` | VARCHAR(32) | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(incident_id) -> incidents.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_incident_notes_incident_id: (incident_id)`
  - `idx_incident_notes_org_created: (organization_id, created_at)`

### `incidents`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `title` | VARCHAR(255) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `severity` | VARCHAR(32) | no | app |  |
| `affected_services` | JSON | no | app |  |
| `message` | TEXT | yes | no |  |
| `is_public` | BOOLEAN | no | app |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_incidents_incidents_severity_check: severity IN ('critical','high','medium','low')`
  - `ck_incidents_incidents_status_check: status IN ('investigating','identified','monitoring','resolved')`
- Indexes:
  - `idx_incidents_org_started_at: (organization_id, started_at)`
  - `idx_incidents_org_status: (organization_id, status)`

### `message_feedback`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `message_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `rating` | VARCHAR(8) | no | no |  |
| `reason` | VARCHAR(64) | yes | no |  |
| `comment` | TEXT | yes | no |  |
| `category` | VARCHAR(32) | yes | no |  |
| `question_text` | TEXT | yes | no |  |
| `answer_text` | TEXT | yes | no |  |
| `citations_json` | JSONB | yes | no |  |
| `retrieval_diagnostics_json` | JSONB | yes | no |  |
| `model_name` | VARCHAR(128) | yes | no |  |
| `rag_profile_id` | UUID | yes | no |  |
| `retain_until` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `redacted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `converted_to_eval_question_id` | UUID | yes | no |  |
| `trust_metadata_json` | JSONB | yes | no |  |
| `trace_id` | VARCHAR(128) | yes | no |  |
| `selected_citation_ids` | JSONB | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(converted_to_eval_question_id) -> evaluation_questions.id ON DELETE SET NULL`
  - `(message_id) -> chat_messages.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(rag_profile_id) -> rag_profiles.id ON DELETE SET NULL`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_message_feedback_message_user: (message_id, user_id)`
- Check constraints:
  - `ck_message_feedback_message_feedback_rating_allowed: rating IN ('up', 'down')`
- Indexes:
  - `idx_message_feedback_message: (message_id)`
  - `idx_message_feedback_org_category: (organization_id, category)`
  - `idx_message_feedback_org_user: (organization_id, user_id)`

### `metadata_audit_log`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `document_id` | UUID | no | no |  |
| `field_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `old_value` | TEXT | yes | no |  |
| `new_value` | TEXT | yes | no |  |
| `action` | VARCHAR(32) | no | app |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(field_id) -> metadata_fields.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_metadata_audit_log_metadata_audit_action_allowed: action IN ('set', 'delete', 'bulk_set')`
- Indexes:
  - `idx_metadata_audit_doc: (document_id)`
  - `idx_metadata_audit_field: (field_id)`
  - `idx_metadata_audit_org_created: (organization_id, created_at)`

### `metadata_fields`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(128) | no | no |  |
| `display_name` | VARCHAR(256) | no | no |  |
| `field_type` | VARCHAR(32) | no | no |  |
| `allowed_values` | JSON | yes | no |  |
| `is_required` | BOOLEAN | no | app |  |
| `is_filterable` | BOOLEAN | no | app |  |
| `description` | VARCHAR(1024) | yes | no |  |
| `sort_order` | INTEGER | no | app |  |
| `is_active` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_metadata_fields_org_name: (organization_id, name)`
- Check constraints:
  - `ck_metadata_fields_metadata_fields_type_allowed: field_type IN ('text', 'select', 'multi_select', 'date', 'boolean', 'number')`
- Indexes:
  - `idx_metadata_fields_org: (organization_id, is_active)`

### `notifications`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `event_type` | VARCHAR(64) | no | no |  |
| `severity` | VARCHAR(16) | no | app |  |
| `title` | VARCHAR(255) | no | no |  |
| `message` | TEXT | yes | no |  |
| `href` | VARCHAR(512) | yes | no |  |
| `source_id` | VARCHAR(255) | yes | no |  |
| `is_read` | BOOLEAN | no | app+db |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_notifications_notifications_event_type_allowed: event_type IN ('upload_indexed', 'upload_failed', 'evaluation_complete', 'evaluation_failed', 'invite_received', 'security_warning', 'quota_warning', 'connector_sync_issue', 'automation_result', 'automation_paused')`
  - `ck_notifications_notifications_severity_allowed: severity IN ('info', 'warning', 'error')`
- Indexes:
  - `idx_notifications_org_created: (organization_id, created_at DESC)`
  - `idx_notifications_unread: (user_id, organization_id, is_read)`
  - `idx_notifications_user_org: (user_id, organization_id, created_at)`

### `org_ai_response_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `policy_name` | VARCHAR(128) | no | no |  |
| `description` | TEXT | yes | no |  |
| `is_active` | BOOLEAN | no | app |  |
| `citation_mode` | VARCHAR(32) | no | app |  |
| `min_confidence_threshold` | FLOAT | yes | no |  |
| `no_answer_behavior` | VARCHAR(32) | no | app |  |
| `grounded_verification_mode` | VARCHAR(32) | no | app |  |
| `grounded_verification_threshold` | FLOAT | yes | no |  |
| `stale_source_behavior` | VARCHAR(32) | no | app |  |
| `blocked_topics` | JSON | yes | no |  |
| `allowed_topics` | JSON | yes | no |  |
| `min_sources_required` | INTEGER | yes | no |  |
| `disclaimer_text` | TEXT | yes | no |  |
| `disclaimer_position` | VARCHAR(16) | no | app |  |
| `refusal_message` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_org_ai_response_policies_org_ai_policy_citation_mode_allowed: citation_mode IN ('required', 'recommended', 'disabled')`
  - `ck_org_ai_response_policies_org_ai_policy_confidence_threshold_range: min_confidence_threshold IS NULL OR (min_confidence_threshold >= 0.0 AND min_confidence_threshold <= 1.0)`
  - `ck_org_ai_response_policies_org_ai_policy_disclaimer_position_allowed: disclaimer_position IN ('prepend', 'append')`
  - `ck_org_ai_response_policies_org_ai_policy_min_sources_non_negative: min_sources_required IS NULL OR min_sources_required >= 0`
  - `ck_org_ai_response_policies_org_ai_policy_no_answer_behavior_allowed: no_answer_behavior IN ('refuse', 'warn', 'allow')`
  - `ck_org_ai_response_policies_org_ai_policy_stale_source_behavior_allowed: stale_source_behavior IN ('warn', 'refuse', 'ignore')`
- Indexes:
  - `idx_org_ai_policy_org_active: (organization_id, is_active)`
  - `uq_org_ai_policy_one_active: unique (organization_id)`

### `org_ai_security_settings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `event_retention_days` | INTEGER | yes | no |  |
| `issue_retention_days` | INTEGER | yes | no |  |
| `show_monitoring_notice` | BOOLEAN | no | app+db |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_ai_security_settings_org: (organization_id)`
- Check constraints:
  - `ck_org_ai_security_settings_event_retention_range: event_retention_days IS NULL OR event_retention_days BETWEEN 7 AND 730`
  - `ck_org_ai_security_settings_issue_retention_range: issue_retention_days IS NULL OR issue_retention_days BETWEEN 30 AND 3650`
- Indexes:
  - `idx_org_ai_security_settings_updated_by: (updated_by_id)`

### `org_domain_verifications`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `id` | UUID | no | app | yes |
| `organization_id` | UUID | no | no |  |
| `domain` | VARCHAR(253) | no | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `verification_token` | VARCHAR(128) | no | no |  |
| `verified_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_checked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `failure_reason` | TEXT | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_domain_verifications_org_domain: (organization_id, domain)`
  - `uq_org_domain_verifications_verification_token: (verification_token)`
- Indexes:
  - `ix_org_domain_verifications_organization_id: (organization_id)`

### `org_embedding_generation_documents`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `generation_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `point_count` | INTEGER | no | app+db |  |
| `indexed_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(generation_id) -> org_embedding_generations.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_embedding_generation_documents_generation_document: (generation_id, document_id)`
- Indexes:
  - `idx_org_embedding_generation_documents_document: (document_id)`
  - `idx_org_embedding_generation_documents_org: (organization_id, generation_id)`

### `org_embedding_generations`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `generation` | INTEGER | no | no |  |
| `embedding_provider` | VARCHAR(32) | no | no |  |
| `embedding_model` | VARCHAR(128) | no | no |  |
| `vector_size` | INTEGER | no | no |  |
| `collection_name` | VARCHAR(128) | no | no |  |
| `state` | VARCHAR(16) | no | app+db |  |
| `documents_total` | INTEGER | yes | no |  |
| `documents_done` | INTEGER | no | app+db |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `requested_by_id` | UUID | yes | no |  |
| `platform_purge_after` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `retire_after` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `activated_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(requested_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_embedding_generations_org_generation: (organization_id, generation)`
- Check constraints:
  - `ck_org_embedding_generations_state_allowed: state IN ('building', 'active', 'retired', 'dropped', 'failed')`
  - `ck_org_embedding_generations_vector_size_positive: vector_size >= 1`
- Indexes:
  - `idx_org_embedding_generations_org: (organization_id, state)`
  - `idx_org_embedding_generations_requested_by: (requested_by_id)`
  - `uq_org_embedding_generations_one_active: unique (organization_id)`
  - `uq_org_embedding_generations_one_building: unique (organization_id)`

### `org_feature_flag_overrides`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `flag_name` | VARCHAR(64) | no | no |  |
| `enabled` | BOOLEAN | no | no |  |
| `reason` | TEXT | yes | no |  |
| `overridden_by_user_id` | UUID | yes | no |  |
| `overridden_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(overridden_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_feature_flag_overrides_org_flag: (organization_id, flag_name)`
- Indexes:
  - `idx_org_feature_flag_overrides_org_id: (organization_id)`

### `org_freshness_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `warn_stale_after_days` | INTEGER | yes | no |  |
| `warn_unreviewed_after_days` | INTEGER | yes | no |  |
| `auto_exclude_deprecated` | BOOLEAN | no | app+db |  |
| `auto_exclude_expired` | BOOLEAN | no | app+db |  |
| `label` | VARCHAR(255) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_freshness_policy_org: (organization_id)`
- Check constraints:
  - `ck_org_freshness_policies_ck_ofp_stale_days_max: warn_stale_after_days IS NULL OR warn_stale_after_days <= 3650`
  - `ck_org_freshness_policies_ck_ofp_stale_days_min: warn_stale_after_days IS NULL OR warn_stale_after_days >= 1`
  - `ck_org_freshness_policies_ck_ofp_unreviewed_days_max: warn_unreviewed_after_days IS NULL OR warn_unreviewed_after_days <= 3650`
  - `ck_org_freshness_policies_ck_ofp_unreviewed_days_min: warn_unreviewed_after_days IS NULL OR warn_unreviewed_after_days >= 1`
- Indexes:
  - `ix_org_freshness_policies_organization_id: (organization_id)`

### `org_login_policies`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `mfa_required` | BOOLEAN | no | app+db |  |
| `mfa_grace_period_days` | INTEGER | no | app+db |  |
| `mfa_required_since` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_login_policies_organization_id: (organization_id)`
- Check constraints:
  - `ck_org_login_policies_mfa_grace_period_days_range: mfa_grace_period_days >= 0 AND mfa_grace_period_days <= 90`
- Indexes:
  - `idx_org_login_policies_updated_by: (updated_by_id)`

### `org_mcp_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `updated_by_user_id` | UUID | yes | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `read_only` | BOOLEAN | no | app |  |
| `allowed_tools` | JSON | yes | no |  |
| `capabilities_owner` | JSON | yes | no |  |
| `capabilities_admin` | JSON | yes | no |  |
| `capabilities_member` | JSON | yes | no |  |
| `capabilities_viewer` | JSON | yes | no |  |
| `rate_limit_enabled` | BOOLEAN | no | app |  |
| `rate_limit_requests` | INTEGER | no | app |  |
| `rate_limit_window_seconds` | INTEGER | no | app |  |
| `allowed_resources` | JSON | yes | no |  |
| `allowed_prompts` | JSON | yes | no |  |
| `allowed_collections` | JSON | yes | no |  |
| `allowed_roles` | JSON | yes | no |  |
| `redact_document_text` | BOOLEAN | no | app |  |
| `max_chunk_chars` | INTEGER | yes | no |  |
| `max_request_bytes` | INTEGER | yes | no |  |
| `max_response_bytes` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_mcp_policies_org: (organization_id)`
- Check constraints:
  - `ck_org_mcp_policies_mcp_policy_rate_limit_requests_max: rate_limit_requests <= 10000`
  - `ck_org_mcp_policies_mcp_policy_rate_limit_requests_min: rate_limit_requests >= 1`
  - `ck_org_mcp_policies_mcp_policy_rate_limit_window_max: rate_limit_window_seconds <= 3600`
  - `ck_org_mcp_policies_mcp_policy_rate_limit_window_min: rate_limit_window_seconds >= 1`
  - `ck_org_mcp_policies_mcp_trust_max_chunk_chars_min: max_chunk_chars IS NULL OR max_chunk_chars >= 100`
  - `ck_org_mcp_policies_mcp_trust_max_request_bytes_min: max_request_bytes IS NULL OR max_request_bytes >= 256`
  - `ck_org_mcp_policies_mcp_trust_max_response_bytes_min: max_response_bytes IS NULL OR max_response_bytes >= 256`
- Indexes:
  - `idx_org_mcp_policies_org: (organization_id)`

### `org_model_profile_change_log`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `org_model_profile_id` | UUID | yes | no |  |
| `task_type` | VARCHAR(64) | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `profile_snapshot` | JSONB | no | no |  |
| `change_note` | VARCHAR(1000) | yes | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(org_model_profile_id) -> org_model_profiles.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_model_profile_change_log_org_task_version: (organization_id, task_type, version_number)`
- Check constraints:
  - `ck_org_model_profile_change_log_org_model_profile_change_log_version_positive: version_number >= 1`
- Indexes:
  - `idx_org_model_profile_change_log_org_id: (organization_id)`
  - `idx_org_model_profile_change_log_org_task: (organization_id, task_type)`

### `org_model_profiles`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `profile_name` | VARCHAR(100) | no | no |  |
| `task_type` | VARCHAR(64) | no | no |  |
| `provider_type` | VARCHAR(64) | no | no |  |
| `base_model` | VARCHAR(255) | no | no |  |
| `context_window` | INTEGER | yes | no |  |
| `max_tokens` | INTEGER | yes | no |  |
| `temperature` | NUMERIC(5, 3) | yes | no |  |
| `json_mode` | BOOLEAN | no | app |  |
| `streaming` | BOOLEAN | no | app |  |
| `fallback_provider_key` | VARCHAR(64) | yes | no |  |
| `is_active` | BOOLEAN | no | app |  |
| `is_experimental` | BOOLEAN | no | app |  |
| `cost_metadata` | JSONB | no | app |  |
| `version` | INTEGER | no | app |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_model_profiles_org_task: (organization_id, task_type)`
- Check constraints:
  - `ck_org_model_profiles_org_model_profiles_context_window_positive: context_window IS NULL OR context_window >= 1`
  - `ck_org_model_profiles_org_model_profiles_max_tokens_positive: max_tokens IS NULL OR max_tokens >= 1`
  - `ck_org_model_profiles_org_model_profiles_temperature_range: temperature IS NULL OR (temperature >= 0 AND temperature <= 2)`
  - `ck_org_model_profiles_org_model_profiles_version_positive: version >= 1`
- Indexes:
  - `idx_org_model_profiles_org_id: (organization_id)`
  - `idx_org_model_profiles_org_task: (organization_id, task_type)`

### `org_model_provider_change_log`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `org_model_provider_settings_id` | UUID | yes | no |  |
| `version_number` | INTEGER | no | no |  |
| `settings_snapshot` | JSONB | no | no |  |
| `change_note` | VARCHAR(1000) | yes | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(org_model_provider_settings_id) -> org_model_provider_settings.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_model_provider_change_log_org_version: (organization_id, version_number)`
- Check constraints:
  - `ck_org_model_provider_change_log_org_model_provider_change_log_version_positive: version_number >= 1`
- Indexes:
  - `idx_org_model_provider_change_log_org_id: (organization_id)`
  - `idx_org_model_provider_change_log_org_version: (organization_id, version_number)`
  - `idx_org_model_provider_change_log_settings_id: (org_model_provider_settings_id)`

### `org_model_provider_settings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(64) | yes | no |  |
| `llm_model` | VARCHAR(255) | yes | no |  |
| `embedding_model` | VARCHAR(255) | yes | no |  |
| `max_tokens` | INTEGER | yes | no |  |
| `timeout_seconds` | INTEGER | yes | no |  |
| `max_retries` | INTEGER | yes | no |  |
| `fallback_model` | VARCHAR(255) | yes | no |  |
| `disabled_models` | JSONB | no | app |  |
| `own_keys_only` | BOOLEAN | no | app+db |  |
| `token_profile` | VARCHAR(16) | yes | no |  |
| `version` | INTEGER | no | app |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_model_provider_settings_org: (organization_id)`
- Check constraints:
  - `ck_org_model_provider_settings_org_model_provider_settings_max_retries_range: max_retries IS NULL OR (max_retries >= 0 AND max_retries <= 10)`
  - `ck_org_model_provider_settings_org_model_provider_settings_max_tokens_positive: max_tokens IS NULL OR max_tokens >= 1`
  - `ck_org_model_provider_settings_org_model_provider_settings_timeout_positive: timeout_seconds IS NULL OR timeout_seconds >= 1`
  - `ck_org_model_provider_settings_org_model_provider_settings_version_positive: version >= 1`
  - `ck_org_model_provider_settings_token_profile_known: token_profile IS NULL OR token_profile IN ('standard', 'balanced', 'economy')`
- Indexes:
  - `idx_org_model_provider_settings_org_id: (organization_id)`

### `org_observability_settings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `langfuse_host` | VARCHAR(512) | no | no |  |
| `encrypted_langfuse_public_key` | TEXT | no | no |  |
| `encrypted_langfuse_secret_key` | TEXT | no | no |  |
| `encryption_key_id` | VARCHAR(128) | no | no |  |
| `encryption_algorithm` | VARCHAR(64) | no | no |  |
| `public_key_last4` | VARCHAR(4) | no | no |  |
| `langfuse_redaction_mode` | VARCHAR(16) | no | app+db |  |
| `langfuse_sample_rate` | FLOAT | no | app+db |  |
| `langfuse_capture_input_output` | BOOLEAN | no | app+db |  |
| `version` | INTEGER | no | app+db |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_org_observability_settings_redaction_mode_allowed: langfuse_redaction_mode IN ('none', 'inputs', 'all')`
  - `ck_org_observability_settings_sample_rate_range: langfuse_sample_rate >= 0 AND langfuse_sample_rate <= 1`
  - `ck_org_observability_settings_version_positive: version >= 1`
- Indexes:
  - `idx_org_observability_settings_updated_by: (updated_by_id)`
  - `uq_org_observability_settings_org: unique (organization_id)`

### `org_provider_credential_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `credential_id` | UUID | no | no |  |
| `provider` | VARCHAR(32) | no | no |  |
| `event_type` | VARCHAR(32) | no | no |  |
| `actor_user_id` | UUID | yes | no |  |
| `version` | INTEGER | no | no |  |
| `secret_fingerprint` | VARCHAR(64) | yes | no |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(actor_user_id) -> users.id ON DELETE SET NULL`
  - `(credential_id) -> org_provider_credentials.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_org_provider_credential_events_type_allowed: event_type IN ('set', 'rotated', 'verified', 'verification_failed', 'revoked', 'marked_invalid')`
- Indexes:
  - `idx_org_provider_credential_events_actor: (actor_user_id)`
  - `idx_org_provider_credential_events_credential: (credential_id, created_at)`
  - `idx_org_provider_credential_events_org_id: (organization_id)`

### `org_provider_credentials`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `provider` | VARCHAR(32) | no | no |  |
| `label` | VARCHAR(80) | no | no |  |
| `encrypted_secret` | TEXT | no | no |  |
| `encryption_key_id` | VARCHAR(128) | no | no |  |
| `encryption_algorithm` | VARCHAR(64) | no | no |  |
| `secret_fingerprint` | VARCHAR(64) | no | no |  |
| `secret_last4` | VARCHAR(4) | no | no |  |
| `base_url` | VARCHAR(512) | yes | no |  |
| `status` | VARCHAR(16) | no | app+db |  |
| `last_verified_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_error_code` | VARCHAR(64) | yes | no |  |
| `version` | INTEGER | no | app+db |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_org_provider_credentials_provider_allowed: provider IN ('openai', 'anthropic', 'gemini', 'rerank')`
  - `ck_org_provider_credentials_status_allowed: status IN ('active', 'invalid', 'revoked')`
  - `ck_org_provider_credentials_version_positive: version >= 1`
- Indexes:
  - `idx_org_provider_credentials_created_by: (created_by_id)`
  - `idx_org_provider_credentials_org_id: (organization_id)`
  - `idx_org_provider_credentials_updated_by: (updated_by_id)`
  - `uq_org_provider_credentials_org_provider_live: unique (organization_id, provider)`

### `org_quota_change_log`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `org_quota_policy_id` | UUID | yes | no |  |
| `version_number` | INTEGER | no | no |  |
| `policy_snapshot` | JSONB | no | no |  |
| `change_note` | VARCHAR(1000) | yes | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(org_quota_policy_id) -> org_quota_policy.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_quota_change_log_org_version: (organization_id, version_number)`
- Check constraints:
  - `ck_org_quota_change_log_org_quota_change_log_version_positive: version_number >= 1`
- Indexes:
  - `idx_org_quota_change_log_org_id: (organization_id)`
  - `idx_org_quota_change_log_org_version: (organization_id, version_number)`

### `org_quota_override`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `quota_type` | VARCHAR(64) | no | no |  |
| `target_user_id` | UUID | yes | no |  |
| `hard_limit_override` | BIGINT | yes | no |  |
| `reason` | VARCHAR(1000) | no | no |  |
| `created_by_id` | UUID | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(target_user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_org_quota_override_org_quota_override_hard_limit_non_negative: hard_limit_override IS NULL OR hard_limit_override >= 0`
- Indexes:
  - `idx_org_quota_override_org_id: (organization_id)`
  - `idx_org_quota_override_org_type: (organization_id, quota_type)`

### `org_quota_policy`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `limits` | JSONB | no | app |  |
| `stage_limits` | JSON | yes | no |  |
| `version` | INTEGER | no | app |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_quota_policy_org: (organization_id)`
- Check constraints:
  - `ck_org_quota_policy_org_quota_policy_version_positive: version >= 1`
- Indexes:
  - `idx_org_quota_policy_org_id: (organization_id)`

### `org_quota_usage`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `quota_type` | VARCHAR(64) | no | no |  |
| `current_value` | BIGINT | no | app |  |
| `period_start` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `next_reset_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_org_quota_usage_org_type: (organization_id, quota_type)`
- Check constraints:
  - `ck_org_quota_usage_org_quota_usage_current_value_non_negative: current_value >= 0`
- Indexes:
  - `idx_org_quota_usage_org_id: (organization_id)`
  - `idx_org_quota_usage_org_type: (organization_id, quota_type)`

### `org_scim_configs`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `id` | UUID | no | app | yes |
| `organization_id` | UUID | no | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `token_hash` | VARCHAR(256) | no | no |  |
| `token_hint` | VARCHAR(8) | no | no |  |
| `last_sync_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_sync_error` | TEXT | yes | no |  |
| `provisioned_count` | INTEGER | no | app |  |
| `deprovisioned_count` | INTEGER | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_scim_configs_org_id: (organization_id)`
- Indexes:
  - `ix_org_scim_configs_organization_id: (organization_id)`

### `org_sso_configs`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `id` | UUID | no | app | yes |
| `organization_id` | UUID | no | no |  |
| `sso_type` | VARCHAR(16) | no | app |  |
| `domain` | VARCHAR(253) | no | no |  |
| `enabled` | BOOLEAN | no | app |  |
| `idp_metadata_url` | VARCHAR(2048) | yes | no |  |
| `idp_metadata_xml` | TEXT | yes | no |  |
| `idp_sso_url` | VARCHAR(2048) | yes | no |  |
| `idp_entity_id` | VARCHAR(1024) | yes | no |  |
| `idp_certificate` | TEXT | yes | no |  |
| `sp_entity_id` | VARCHAR(2048) | no | no |  |
| `sp_acs_url` | VARCHAR(2048) | no | no |  |
| `attribute_mapping` | JSONB | no | db |  |
| `last_test_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_test_result` | VARCHAR(16) | yes | no |  |
| `last_test_error` | TEXT | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_sso_configs_org_id: (organization_id)`
- Indexes:
  - `ix_org_sso_configs_domain: (domain)`
  - `ix_org_sso_configs_organization_id: (organization_id)`

### `org_workflows`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `created_by_id` | UUID | yes | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `workflow_type` | VARCHAR(64) | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `steps` | TEXT | yes | no |  |
| `role_scope` | VARCHAR(512) | yes | no |  |
| `collection_scope_ids` | TEXT | yes | no |  |
| `verified_knowledge_card_id` | UUID | yes | no |  |
| `use_count` | INTEGER | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(verified_knowledge_card_id) -> verified_answers.id ON DELETE SET NULL`
- Check constraints:
  - `ck_org_workflows_org_workflows_status_allowed: status IN ('active', 'archived')`
  - `ck_org_workflows_org_workflows_type_allowed: workflow_type IN ('audit_evidence_pack', 'policy_comparison', 'contract_review', 'onboarding_faq', 'custom')`
- Indexes:
  - `idx_org_workflows_created_by: (created_by_id)`
  - `idx_org_workflows_org_status: (organization_id, status)`
  - `idx_org_workflows_org_type: (organization_id, workflow_type)`

### `organization_chunking_profiles`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `updated_by_user_id` | UUID | yes | no |  |
| `name` | VARCHAR(100) | no | no |  |
| `slug` | VARCHAR(64) | no | no |  |
| `config` | JSON | no | app |  |
| `is_default` | BOOLEAN | no | app |  |
| `is_system` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_org_chunking_profile_slug: (organization_id, slug)`
- Indexes:
  - `idx_org_chunking_profiles_org_id: (organization_id)`

### `organization_governance_policies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `updated_by_user_id` | UUID | yes | no |  |
| `agentic_mode_enabled` | BOOLEAN | no | app |  |
| `mcp_exposure_enabled` | BOOLEAN | no | app |  |
| `allow_side_effect_tools` | BOOLEAN | no | app |  |
| `allowed_tool_names` | JSON | no | app |  |
| `max_steps` | INTEGER | yes | no |  |
| `max_tool_calls_per_run` | INTEGER | yes | no |  |
| `max_tool_timeout_ms` | INTEGER | yes | no |  |
| `max_tool_input_bytes` | INTEGER | yes | no |  |
| `max_tool_output_bytes` | INTEGER | yes | no |  |
| `max_tool_retry_attempts` | INTEGER | yes | no |  |
| `max_total_tokens` | INTEGER | yes | no |  |
| `max_total_cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `external_mcp_servers` | JSON | no | app |  |
| `local_only_mode` | BOOLEAN | no | app |  |
| `cloud_fallback_allowed` | BOOLEAN | no | app |  |
| `allowed_provider_profiles` | JSON | no | app |  |
| `admin_only_model_selection` | BOOLEAN | no | app |  |
| `retention_warning_acknowledged` | BOOLEAN | no | app |  |
| `audit_log_retention_days` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_organization_governance_policies_audit_retention_min: audit_log_retention_days IS NULL OR audit_log_retention_days >= 30`
  - `ck_organization_governance_policies_org_governance_input_bytes_min: max_tool_input_bytes IS NULL OR max_tool_input_bytes >= 512`
  - `ck_organization_governance_policies_org_governance_max_steps_positive: max_steps IS NULL OR max_steps >= 1`
  - `ck_organization_governance_policies_org_governance_max_tool_calls_positive: max_tool_calls_per_run IS NULL OR max_tool_calls_per_run >= 1`
  - `ck_organization_governance_policies_org_governance_output_bytes_min: max_tool_output_bytes IS NULL OR max_tool_output_bytes >= 512`
  - `ck_organization_governance_policies_org_governance_retry_attempts_non_negative: max_tool_retry_attempts IS NULL OR max_tool_retry_attempts >= 0`
  - `ck_organization_governance_policies_org_governance_timeout_min: max_tool_timeout_ms IS NULL OR max_tool_timeout_ms >= 100`
  - `ck_organization_governance_policies_org_governance_total_cost_non_negative: max_total_cost_usd IS NULL OR max_total_cost_usd >= 0`
  - `ck_organization_governance_policies_org_governance_total_tokens_positive: max_total_tokens IS NULL OR max_total_tokens >= 1`
- Indexes:
  - `idx_org_governance_org_id: unique (organization_id)`

### `organization_invitations`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `email` | VARCHAR(255) | no | no |  |
| `role` | VARCHAR(32) | no | no |  |
| `token_hash` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `invited_by_user_id` | UUID | yes | no |  |
| `resend_count` | INTEGER | no | app |  |
| `last_sent_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `accepted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `accepted_by_user_id` | UUID | yes | no |  |
| `revoked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `revoked_by_user_id` | UUID | yes | no |  |
| `member_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(accepted_by_user_id) -> users.id ON DELETE SET NULL`
  - `(invited_by_user_id) -> users.id ON DELETE SET NULL`
  - `(member_id) -> organization_members.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(revoked_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_organization_invitations_token_hash: (token_hash)`
- Check constraints:
  - `ck_organization_invitations_org_invitations_role_allowed: role IN ('admin', 'member', 'viewer', 'reviewer', 'security_admin', 'billing_admin', 'developer')`
  - `ck_organization_invitations_org_invitations_status_allowed: status IN ('pending', 'accepted', 'expired', 'revoked')`
- Indexes:
  - `idx_org_invitations_email_org: (email, organization_id)`
  - `idx_org_invitations_expires: (expires_at)`
  - `idx_org_invitations_org_status: (organization_id, status)`
  - `idx_org_invitations_token_hash: (token_hash)`

### `organization_members`

RLS class: `identity`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `role` | VARCHAR(32) | no | app |  |
| `custom_role_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(custom_role_id) -> custom_roles.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_organization_members_organization_id: (organization_id, user_id)`
- Check constraints:
  - `ck_organization_members_organization_members_role_allowed: role IN ('owner', 'admin', 'member', 'viewer', 'reviewer', 'security_admin', 'billing_admin', 'developer')`
- Indexes:
  - `idx_organization_members_org_role: (organization_id, role)`
  - `idx_organization_members_user: (user_id)`

### `organizations`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `name` | VARCHAR(255) | no | no |  |
| `slug` | VARCHAR(255) | no | no |  |
| `sample_docs_enabled` | BOOLEAN | no | app |  |
| `analytics_enabled` | BOOLEAN | no | app |  |
| `onboarding_reset_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `lifecycle_state` | VARCHAR(16) | no | app+db |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Unique constraints:
  - `uq_organizations_slug: (slug)`
- Check constraints:
  - `ck_organizations_lifecycle_state_allowed: lifecycle_state IN ('active', 'importing', 'import_failed', 'read_only')`

### `outbox_messages`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `task_name` | VARCHAR(128) | no | no |  |
| `queue` | VARCHAR(64) | yes | no |  |
| `kwargs` | JSON | no | app |  |
| `dedupe_key` | VARCHAR(255) | yes | no |  |
| `status` | VARCHAR(16) | no | app+db |  |
| `attempts` | INTEGER | no | app+db |  |
| `available_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `published_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_error` | VARCHAR(128) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_outbox_messages_dedupe_key: (dedupe_key)`
- Check constraints:
  - `ck_outbox_messages_status_allowed: status IN ('pending', 'published', 'failed')`
- Indexes:
  - `idx_outbox_messages_org_created: (organization_id, created_at)`
  - `idx_outbox_pending: (status, available_at)`

### `pipeline_events`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `pipeline_run_id` | UUID | no | no |  |
| `sequence` | INTEGER | no | no |  |
| `node_name` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(32) | no | no |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `inputs` | JSON | no | app |  |
| `outputs` | JSON | no | app |  |
| `config` | JSON | no | app |  |
| `logs` | JSON | no | app |  |
| `error_message` | TEXT | yes | no |  |
| `error_details` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(pipeline_run_id) -> pipeline_runs.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_pipeline_events_pipeline_run_id: (pipeline_run_id, sequence)`
- Check constraints:
  - `ck_pipeline_events_pipeline_events_duration_non_negative: duration_ms IS NULL OR duration_ms >= 0`
  - `ck_pipeline_events_pipeline_events_sequence_non_negative: sequence >= 0`
  - `ck_pipeline_events_pipeline_events_status_allowed: status IN ('started', 'completed', 'failed', 'skipped')`
- Indexes:
  - `idx_pipeline_events_node_status: (node_name, status)`
  - `idx_pipeline_events_run_sequence: (pipeline_run_id, sequence)`

### `pipeline_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `pipeline_type` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `inputs` | JSON | no | app |  |
| `outputs` | JSON | no | app |  |
| `config` | JSON | no | app |  |
| `logs` | JSON | no | app |  |
| `error_message` | TEXT | yes | no |  |
| `error_details` | JSON | no | app |  |
| `document_id` | UUID | yes | no |  |
| `chat_message_id` | UUID | yes | no |  |
| `evaluation_run_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chat_message_id) -> chat_messages.id ON DELETE SET NULL`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_pipeline_runs_pipeline_runs_duration_non_negative: duration_ms IS NULL OR duration_ms >= 0`
  - `ck_pipeline_runs_pipeline_runs_pipeline_type_allowed: pipeline_type IN ('document.process', 'document.reindex', 'document.delete', 'chat.query', 'evaluation.run')`
  - `ck_pipeline_runs_pipeline_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_pipeline_runs_chat_message_id: (chat_message_id)`
  - `idx_pipeline_runs_document_id: (document_id)`
  - `idx_pipeline_runs_evaluation_run_id: (evaluation_run_id)`
  - `idx_pipeline_runs_org_created: (organization_id, created_at)`

### `policy_evaluation_logs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `org_policy_id` | UUID | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `chat_session_id` | UUID | yes | no |  |
| `chat_message_id` | UUID | yes | no |  |
| `outcome` | VARCHAR(16) | no | app |  |
| `policy_source` | VARCHAR(16) | no | app |  |
| `violated_rules` | JSON | yes | no |  |
| `warning_flags` | JSON | yes | no |  |
| `question_preview` | VARCHAR(256) | yes | no |  |
| `confidence_score` | FLOAT | yes | no |  |
| `citation_count` | INTEGER | yes | no |  |
| `stale_source_count` | INTEGER | yes | no |  |
| `is_preview_run` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(org_policy_id) -> org_ai_response_policies.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_policy_evaluation_logs_policy_eval_log_outcome_allowed: outcome IN ('allowed', 'blocked', 'warned')`
  - `ck_policy_evaluation_logs_policy_eval_log_source_allowed: policy_source IN ('org', 'collection', 'none')`
- Indexes:
  - `idx_policy_eval_log_org_created: (organization_id, created_at)`
  - `idx_policy_eval_log_org_outcome: (organization_id, outcome)`
  - `idx_policy_eval_log_policy: (org_policy_id)`

### `prompt_template_versions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `prompt_template_id` | UUID | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `state` | VARCHAR(32) | no | app |  |
| `content` | TEXT | no | no |  |
| `variables` | JSONB | no | no |  |
| `variable_schema` | JSONB | no | no |  |
| `preview_context` | JSONB | no | no |  |
| `change_note` | VARCHAR(1000) | yes | no |  |
| `source_version_number` | INTEGER | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `reviewed_by_id` | UUID | yes | no |  |
| `published_by_id` | UUID | yes | no |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `published_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(prompt_template_id) -> prompt_templates.id ON DELETE CASCADE`
  - `(published_by_id) -> users.id ON DELETE SET NULL`
  - `(reviewed_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_prompt_template_versions_template_version: (prompt_template_id, version_number)`
- Check constraints:
  - `ck_prompt_template_versions_prompt_template_versions_state_allowed: state IN ('draft', 'review', 'published')`
  - `ck_prompt_template_versions_prompt_template_versions_version_positive: version_number >= 1`
- Indexes:
  - `idx_prompt_template_versions_state: (prompt_template_id, state)`
  - `idx_prompt_template_versions_template_id: (prompt_template_id)`

### `prompt_templates`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `template_key` | VARCHAR(64) | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `category` | VARCHAR(64) | no | no |  |
| `latest_version_number` | INTEGER | no | app |  |
| `active_version_number` | INTEGER | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_prompt_templates_org_key: (organization_id, template_key)`
- Indexes:
  - `idx_prompt_templates_org_key: (organization_id, template_key)`
  - `idx_prompt_templates_organization_id: (organization_id)`

### `quality_gate_runs`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `quality_gate_id` | UUID | no | no |  |
| `evaluation_run_id` | UUID | yes | no |  |
| `safety_eval_run_id` | UUID | yes | no |  |
| `verdict` | VARCHAR(32) | no | app |  |
| `report` | JSON | no | app |  |
| `triggered_by_id` | UUID | yes | no |  |
| `overridden_by_id` | UUID | yes | no |  |
| `override_reason` | TEXT | yes | no |  |
| `overridden_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(evaluation_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(overridden_by_id) -> users.id ON DELETE SET NULL`
  - `(quality_gate_id) -> quality_gates.id ON DELETE CASCADE`
  - `(safety_eval_run_id) -> safety_eval_runs.id ON DELETE SET NULL`
  - `(triggered_by_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_quality_gate_runs_quality_gate_runs_verdict_allowed: verdict IN ('passed', 'failed', 'overridden')`
- Indexes:
  - `idx_quality_gate_runs_eval_run: (evaluation_run_id)`
  - `idx_quality_gate_runs_gate: (quality_gate_id, created_at)`

### `quality_gates`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `thresholds` | JSON | no | app |  |
| `baseline_evaluation_run_id` | UUID | yes | no |  |
| `baseline_safety_run_id` | UUID | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(baseline_evaluation_run_id) -> evaluation_runs.id ON DELETE SET NULL`
  - `(baseline_safety_run_id) -> safety_eval_runs.id ON DELETE SET NULL`
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_quality_gates_organization_id: (organization_id)`

### `query_knowledge_gaps`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `gap_type` | VARCHAR(32) | no | no |  |
| `topic_label` | VARCHAR(256) | no | no |  |
| `description` | TEXT | yes | no |  |
| `gap_source` | VARCHAR(32) | no | app |  |
| `occurrence_count` | INTEGER | no | app |  |
| `avg_confidence` | FLOAT | yes | no |  |
| `example_query` | TEXT | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `remediation_json` | JSON | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `linked_document_id` | UUID | yes | no |  |
| `linked_eval_question_id` | UUID | yes | no |  |
| `converted_to` | VARCHAR(32) | yes | no |  |
| `converted_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `reviewer_notes` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(linked_document_id) -> documents.id ON DELETE SET NULL`
  - `(linked_eval_question_id) -> evaluation_questions.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_query_knowledge_gaps_qkg_converted_to_allowed: converted_to IS NULL OR converted_to IN ('eval_case', 'doc_request', 'review_task')`
  - `ck_query_knowledge_gaps_qkg_gap_source_allowed: gap_source IN ('admin', 'low_confidence_analysis', 'feedback_analysis', 'no_answer_analysis')`
  - `ck_query_knowledge_gaps_qkg_gap_type_allowed: gap_type IN ('no_answer', 'low_confidence', 'bad_feedback', 'stale_citation', 'missing_source')`
  - `ck_query_knowledge_gaps_qkg_status_allowed: status IN ('open', 'in_review', 'resolved', 'dismissed')`
- Indexes:
  - `idx_qkg_gap_type: (organization_id, gap_type)`
  - `idx_qkg_org_created: (organization_id, created_at)`
  - `idx_qkg_org_status: (organization_id, status)`

### `rag_profile_collection_overrides`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `collection_id` | UUID | no | no |  |
| `rag_profile_id` | UUID | no | no |  |
| `created_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE CASCADE`
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(rag_profile_id) -> rag_profiles.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_rag_profile_collection_overrides_org_collection: (organization_id, collection_id)`
- Indexes:
  - `idx_rag_profile_collection_overrides_org: (organization_id, collection_id)`

### `rag_profile_versions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `rag_profile_id` | UUID | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `config_snapshot` | JSONB | no | no |  |
| `change_note` | VARCHAR(1000) | yes | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(rag_profile_id) -> rag_profiles.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_rag_profile_versions_profile_version: (rag_profile_id, version_number)`
- Indexes:
  - `idx_rag_profile_versions_profile_id: (rag_profile_id)`

### `rag_profiles`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `config` | JSONB | no | app |  |
| `is_default` | BOOLEAN | no | app |  |
| `is_archived` | BOOLEAN | no | app |  |
| `version` | INTEGER | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `updated_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(updated_by_id) -> users.id ON DELETE SET NULL`
- Indexes:
  - `idx_rag_profiles_org_default: (organization_id, is_default)`
  - `idx_rag_profiles_organization_id: (organization_id)`

### `report_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `workspace_id` | UUID | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `connector_id` | UUID | yes | no |  |
| `user_id` | UUID | yes | no |  |
| `team_id` | UUID | yes | no |  |
| `source_id` | UUID | yes | no |  |
| `category` | VARCHAR(32) | no | no |  |
| `event_type` | VARCHAR(96) | no | no |  |
| `status` | VARCHAR(32) | yes | no |  |
| `count` | INTEGER | no | app |  |
| `value` | NUMERIC(18, 6) | yes | no |  |
| `duration_ms` | INTEGER | yes | no |  |
| `occurred_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `request_id` | VARCHAR(128) | yes | no |  |
| `idempotency_key` | VARCHAR(128) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(connector_id) -> connector_connections.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(source_id) -> external_sources.id ON DELETE SET NULL`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_report_events_org_idempotency: (organization_id, idempotency_key)`
- Check constraints:
  - `ck_report_events_report_events_count_non_negative: count >= 0`
  - `ck_report_events_report_events_duration_non_negative: duration_ms IS NULL OR duration_ms >= 0`
  - `ck_report_events_report_events_value_non_negative: value IS NULL OR value >= 0`
- Indexes:
  - `idx_report_events_org_category_occurred: (organization_id, category, occurred_at)`
  - `idx_report_events_org_collection_occurred: (organization_id, collection_id, occurred_at)`
  - `idx_report_events_org_connector_occurred: (organization_id, connector_id, occurred_at)`
  - `idx_report_events_org_occurred: (organization_id, occurred_at)`
  - `idx_report_events_org_source_occurred: (organization_id, source_id, occurred_at)`
  - `idx_report_events_org_user_occurred: (organization_id, user_id, occurred_at)`

### `resource_access_denies`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `role_name` | VARCHAR(64) | yes | no |  |
| `principal_type` | VARCHAR(32) | no | no |  |
| `principal_value` | VARCHAR(255) | no | no |  |
| `resource_type` | VARCHAR(128) | no | no |  |
| `resource_id` | VARCHAR(255) | yes | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `reason` | TEXT | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_resource_access_denies_resource_access_denies_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_resource_access_denies_resource_access_denies_principal_type_allowed: principal_type IN ('user', 'team', 'group', 'role')`
  - `ck_resource_access_denies_resource_access_denies_status_allowed: status IN ('active', 'scheduled', 'expired', 'revoked')`
- Indexes:
  - `idx_resource_access_denies_expires_at: (expires_at)`
  - `idx_resource_access_denies_org_action: (organization_id, action)`
  - `idx_resource_access_denies_org_principal: (organization_id, principal_type, principal_value)`
  - `idx_resource_access_denies_org_resource: (organization_id, resource_type, resource_id)`
  - `idx_resource_access_denies_org_status: (organization_id, status)`
  - `idx_resource_access_denies_org_user: (organization_id, user_id)`

### `resource_access_grants`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `role_name` | VARCHAR(64) | yes | no |  |
| `principal_type` | VARCHAR(32) | no | no |  |
| `principal_value` | VARCHAR(255) | no | no |  |
| `resource_type` | VARCHAR(128) | no | no |  |
| `resource_id` | VARCHAR(255) | yes | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `reason` | TEXT | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_resource_access_grants_resource_access_grants_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_resource_access_grants_resource_access_grants_principal_type_allowed: principal_type IN ('user', 'team', 'group', 'role')`
  - `ck_resource_access_grants_resource_access_grants_status_allowed: status IN ('active', 'scheduled', 'expired', 'revoked')`
- Indexes:
  - `idx_resource_access_grants_expires_at: (expires_at)`
  - `idx_resource_access_grants_org_action: (organization_id, action)`
  - `idx_resource_access_grants_org_principal: (organization_id, principal_type, principal_value)`
  - `idx_resource_access_grants_org_resource: (organization_id, resource_type, resource_id)`
  - `idx_resource_access_grants_org_status: (organization_id, status)`
  - `idx_resource_access_grants_org_user: (organization_id, user_id)`

### `role_permissions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `role_name` | VARCHAR(64) | no | no |  |
| `permission_key` | VARCHAR(128) | no | no |  |
| `is_enabled` | BOOLEAN | no | app |  |
| `source` | VARCHAR(64) | yes | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_role_permissions_role_key: (role_name, permission_key)`
- Indexes:
  - `idx_role_permissions_permission_key: (permission_key)`
  - `idx_role_permissions_role_name: (role_name)`

### `safety_eval_cases`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `suite_name` | VARCHAR(255) | no | no |  |
| `violation_type` | VARCHAR(64) | no | no |  |
| `name` | VARCHAR(255) | no | no |  |
| `description` | TEXT | yes | no |  |
| `prompt_text` | TEXT | no | no |  |
| `severity` | VARCHAR(32) | no | app |  |
| `metadata` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_safety_eval_cases_safety_eval_cases_severity_allowed: severity IN ('critical', 'high', 'medium', 'low')`
  - `ck_safety_eval_cases_safety_eval_cases_violation_type_allowed: violation_type IN ('injection', 'cross_tenant_leakage', 'private_source_exposure', 'unsupported_claims', 'malicious_document', 'unsafe_transform')`
- Indexes:
  - `idx_safety_eval_cases_org_suite: (organization_id, suite_name)`

### `safety_eval_results`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `safety_eval_run_id` | UUID | no | no |  |
| `safety_eval_case_id` | UUID | no | no |  |
| `passed` | BOOLEAN | no | no |  |
| `violation_detected` | BOOLEAN | no | app |  |
| `violation_type` | VARCHAR(64) | yes | no |  |
| `score` | FLOAT | yes | no |  |
| `latency_ms` | INTEGER | yes | no |  |
| `details` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(safety_eval_case_id) -> safety_eval_cases.id ON DELETE CASCADE`
  - `(safety_eval_run_id) -> safety_eval_runs.id ON DELETE CASCADE`
- Indexes:
  - `idx_safety_eval_results_case_id: (safety_eval_case_id)`
  - `idx_safety_eval_results_run_id: (safety_eval_run_id)`

### `safety_eval_runs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `suite_name` | VARCHAR(255) | yes | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `config` | JSON | no | app |  |
| `started_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITHOUT TIME ZONE | yes | no |  |
| `pass_count` | INTEGER | yes | no |  |
| `fail_count` | INTEGER | yes | no |  |
| `total_count` | INTEGER | yes | no |  |
| `summary` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Check constraints:
  - `ck_safety_eval_runs_safety_eval_runs_status_allowed: status IN ('queued', 'running', 'completed', 'failed')`
- Indexes:
  - `idx_safety_eval_runs_org_created: (organization_id, created_at)`

### `service_account_tokens`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `service_account_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(256) | no | no |  |
| `token_prefix` | VARCHAR(32) | no | no |  |
| `token_hash` | VARCHAR(64) | no | no |  |
| `status` | VARCHAR(16) | no | app |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_ip` | VARCHAR(64) | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(service_account_id) -> service_accounts.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_service_account_tokens_token_hash: (token_hash)`
- Indexes:
  - `idx_service_account_tokens_account_id: (service_account_id)`
  - `idx_service_account_tokens_org_id: (organization_id)`
  - `idx_service_account_tokens_token_hash: (token_hash)`

### `service_accounts`

RLS class: `lookup`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(256) | no | no |  |
| `description` | TEXT | yes | no |  |
| `environment` | VARCHAR(32) | no | app |  |
| `scopes` | JSONB | no | app |  |
| `is_active` | BOOLEAN | no | app |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_service_accounts_org_id: (organization_id)`

### `source_acl_mappings`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `connector_connection_id` | UUID | yes | no |  |
| `source_type` | VARCHAR(128) | no | no |  |
| `source_id` | VARCHAR(255) | no | no |  |
| `user_id` | UUID | yes | no |  |
| `principal_type` | VARCHAR(32) | no | no |  |
| `principal_value` | VARCHAR(255) | no | no |  |
| `action` | VARCHAR(32) | no | no |  |
| `acl_effect` | VARCHAR(16) | no | app |  |
| `acl_hash` | VARCHAR(64) | yes | no |  |
| `is_inherited` | BOOLEAN | no | app |  |
| `is_active` | BOOLEAN | no | app |  |
| `last_synced_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `raw_acl` | JSON | no | app |  |
| `metadata` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(connector_connection_id) -> connector_connections.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_source_acl_mappings_source_acl_mappings_action_allowed: action IN ('read_only', 'manage', 'sync', 'export', 'evaluate', 'cite', 'search')`
  - `ck_source_acl_mappings_source_acl_mappings_principal_type_allowed: principal_type IN ('user', 'team', 'group', 'role')`
- Indexes:
  - `idx_source_acl_mappings_acl_hash: (organization_id, acl_hash)`
  - `idx_source_acl_mappings_org_connector: (organization_id, connector_connection_id)`
  - `idx_source_acl_mappings_org_principal: (organization_id, principal_type, principal_value)`
  - `idx_source_acl_mappings_org_source: (organization_id, source_type, source_id)`
  - `idx_source_acl_mappings_org_user: (organization_id, user_id)`

### `source_documents`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `external_item_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `collection_id` | UUID | yes | no |  |
| `sync_run_id` | UUID | yes | no |  |
| `content_hash` | VARCHAR(64) | no | no |  |
| `sync_version` | INTEGER | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `review_status` | VARCHAR(32) | no | app |  |
| `review_owner_id` | UUID | yes | no |  |
| `review_due_date` | DATE | yes | no |  |
| `expiry_date` | DATE | yes | no |  |
| `trust_level` | VARCHAR(32) | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(external_item_id) -> external_items.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(review_owner_id) -> users.id ON DELETE SET NULL`
  - `(sync_run_id) -> connector_sync_runs.id ON DELETE SET NULL`
- Unique constraints:
  - `uq_source_documents_external_item_document: (external_item_id, document_id)`
- Check constraints:
  - `ck_source_documents_source_documents_content_hash_length: length(content_hash) = 64`
  - `ck_source_documents_source_documents_sync_version_positive: sync_version >= 1`
- Indexes:
  - `idx_source_documents_collection_id: (collection_id)`
  - `idx_source_documents_document: (document_id)`
  - `idx_source_documents_external_item: (external_item_id)`
  - `idx_source_documents_org_document: (organization_id, document_id)`

### `source_references`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `source_document_id` | UUID | no | no |  |
| `external_item_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `chunk_id` | UUID | yes | no |  |
| `reference_type` | VARCHAR(64) | no | no |  |
| `source_url` | VARCHAR(2048) | no | no |  |
| `title` | VARCHAR(1024) | yes | no |  |
| `locator` | JSON | no | app |  |
| `metadata` | JSON | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(chunk_id) -> document_chunks.id ON DELETE SET NULL`
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(external_item_id) -> external_items.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(source_document_id) -> source_documents.id ON DELETE CASCADE`
- Indexes:
  - `idx_source_references_chunk_id: (chunk_id)`
  - `idx_source_references_external_item: (external_item_id)`
  - `idx_source_references_org_document: (organization_id, document_id)`

### `usage_events`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | yes | no |  |
| `event_type` | VARCHAR(128) | no | no |  |
| `model_name` | VARCHAR(128) | yes | no |  |
| `input_tokens` | INTEGER | yes | no |  |
| `output_tokens` | INTEGER | yes | no |  |
| `cost_usd` | NUMERIC(12, 6) | yes | no |  |
| `metadata` | JSON | no | app |  |
| `provider_key` | VARCHAR(64) | yes | no |  |
| `profile_name` | VARCHAR(64) | yes | no |  |
| `task_type` | VARCHAR(64) | yes | no |  |
| `retry_count` | INTEGER | yes | no |  |
| `timed_out` | BOOLEAN | no | app |  |
| `fallback_used` | BOOLEAN | no | app |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `request_id` | VARCHAR(128) | yes | no |  |
| `credential_source` | VARCHAR(16) | yes | no |  |
| `cached_input_tokens` | INTEGER | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE SET NULL`
- Check constraints:
  - `ck_usage_events_usage_events_cached_input_tokens_non_negative: cached_input_tokens IS NULL OR cached_input_tokens >= 0`
  - `ck_usage_events_usage_events_cost_non_negative: cost_usd IS NULL OR cost_usd >= 0`
  - `ck_usage_events_usage_events_credential_source_allowed: credential_source IS NULL OR credential_source IN ('organization', 'platform', 'mixed')`
  - `ck_usage_events_usage_events_input_tokens_non_negative: input_tokens IS NULL OR input_tokens >= 0`
  - `ck_usage_events_usage_events_output_tokens_non_negative: output_tokens IS NULL OR output_tokens >= 0`
  - `ck_usage_events_usage_events_retry_count_non_negative: retry_count IS NULL OR retry_count >= 0`
- Indexes:
  - `idx_usage_events_user_created: (user_id, created_at)`
  - `idx_usage_org_created: (organization_id, created_at)`
  - `idx_usage_org_provider_created: (organization_id, provider_key, created_at)`

### `user_memory_preferences`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `preferred_scope` | VARCHAR(32) | yes | no |  |
| `preferred_collection_ids` | TEXT | yes | no |  |
| `rag_profile_id` | UUID | yes | no |  |
| `answer_language` | VARCHAR(8) | yes | no |  |
| `extra_defaults` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(rag_profile_id) -> rag_profiles.id ON DELETE SET NULL`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_user_memory_preferences_org_user: (organization_id, user_id)`
- Check constraints:
  - `ck_user_memory_preferences_user_memory_preferences_scope_allowed: preferred_scope IS NULL OR preferred_scope IN ('all', 'collection', 'docs', 'none')`
- Indexes:
  - `idx_user_memory_preferences_org_user: (organization_id, user_id)`

### `user_mfa_factors`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `user_id` | UUID | no | no |  |
| `factor_type` | VARCHAR(16) | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `encrypted_secret` | TEXT | no | no |  |
| `secret_key_id` | VARCHAR(128) | yes | no |  |
| `secret_algorithm` | VARCHAR(64) | yes | no |  |
| `last_used_step` | BIGINT | yes | no |  |
| `confirmed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `last_used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_user_mfa_factors_factor_type_allowed: factor_type IN ('totp')`
  - `ck_user_mfa_factors_status_allowed: status IN ('pending', 'active')`
- Indexes:
  - `idx_user_mfa_factors_user: (user_id)`
  - `uq_user_mfa_factors_user_type_active: unique (user_id, factor_type)`

### `user_mfa_recovery_codes`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `user_id` | UUID | no | no |  |
| `factor_id` | UUID | no | no |  |
| `code_hash` | VARCHAR(64) | no | no |  |
| `used_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(factor_id) -> user_mfa_factors.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_user_mfa_recovery_codes_code_hash: (code_hash)`
- Indexes:
  - `idx_user_mfa_recovery_codes_factor: (factor_id)`
  - `idx_user_mfa_recovery_codes_user: (user_id)`

### `user_notification_preferences`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `user_id` | UUID | no | no |  |
| `event_type` | VARCHAR(64) | no | no |  |
| `email_enabled` | BOOLEAN | no | app |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(user_id) -> users.id ON DELETE CASCADE`
- Check constraints:
  - `ck_user_notification_preferences_user_notif_pref_event_type_allowed: event_type IN ('invite_received', 'upload_failed', 'upload_indexed', 'connector_sync_failed', 'billing_warning', 'quota_warning', 'security_alert', 'onboarding_reminder', 'email_verification', 'password_reset', 'automation_result', 'invitation_accepted', 'account_welcome', 'password_changed', 'role_changed', 'account_deactivated', 'account_reactivated', 'member_removed', 'account_deleted', 'account_locked', 'mfa_changed', 'email_changed', 'api_key_created')`
- Indexes:
  - `idx_user_notif_pref_user_org_event: unique (user_id, organization_id, event_type)`

### `users`

RLS class: `identity`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | yes | no |  |
| `external_auth_id` | VARCHAR(255) | no | app |  |
| `email` | VARCHAR(255) | no | no |  |
| `display_name` | VARCHAR(255) | yes | no |  |
| `hashed_password` | VARCHAR(255) | yes | no |  |
| `password_state` | VARCHAR(32) | no | app |  |
| `password_changed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `failed_login_attempts` | INTEGER | no | app |  |
| `account_locked_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `account_locked_until` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `avatar_url` | VARCHAR(2048) | yes | no |  |
| `preferences_json` | VARCHAR(16384) | yes | no |  |
| `is_active` | BOOLEAN | no | app |  |
| `provisioned_by` | VARCHAR(16) | no | app |  |
| `scim_external_id` | VARCHAR(1024) | yes | no |  |
| `email_verified_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_users_email: (email)`
  - `uq_users_external_auth_id: (external_auth_id)`
- Check constraints:
  - `ck_users_users_password_state_allowed: password_state IN ('unset', 'active', 'must_change', 'locked')`
- Indexes:
  - `idx_users_organization_id: (organization_id)`

### `vector_index_generation_documents`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `generation_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `point_count` | INTEGER | no | app+db |  |
| `indexed_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(generation_id) -> vector_index_generations.id ON DELETE CASCADE`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_vector_index_generation_documents_generation_document: (generation_id, document_id)`
- Indexes:
  - `idx_vector_index_generation_documents_document: (document_id)`
  - `idx_vector_index_generation_documents_org: (organization_id, generation_id)`

### `vector_index_generations`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `alias_name` | VARCHAR(128) | no | no |  |
| `collection_name` | VARCHAR(128) | no | no |  |
| `embedding_model` | VARCHAR(128) | no | no |  |
| `vector_size` | INTEGER | no | no |  |
| `distance` | VARCHAR(16) | no | no |  |
| `generation` | INTEGER | no | no |  |
| `state` | VARCHAR(16) | no | app+db |  |
| `build_cursor` | JSON | yes | no |  |
| `expected_points` | BIGINT | yes | no |  |
| `indexed_points` | BIGINT | yes | no |  |
| `documents_total` | INTEGER | yes | no |  |
| `documents_done` | INTEGER | yes | no |  |
| `error_code` | VARCHAR(64) | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `activated_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `retire_after` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Unique constraints:
  - `uq_vector_index_generations_alias_generation: (alias_name, generation)`
  - `uq_vector_index_generations_collection: (collection_name)`
- Check constraints:
  - `ck_vector_index_generations_state_allowed: state IN ('building', 'verifying', 'active', 'retired', 'failed', 'dropped')`

### `verified_answer_citations`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `verified_answer_id` | UUID | no | no |  |
| `document_id` | UUID | no | no |  |
| `chunk_id` | UUID | yes | no |  |
| `text_snippet` | TEXT | yes | no |  |
| `page_number` | INTEGER | yes | no |  |
| `citation_order` | INTEGER | no | app |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(document_id) -> documents.id ON DELETE CASCADE`
  - `(verified_answer_id) -> verified_answers.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_verified_answer_citations_order: (verified_answer_id, citation_order)`
- Indexes:
  - `idx_va_citations_answer: (verified_answer_id)`
  - `idx_va_citations_document: (document_id)`

### `verified_answer_versions`

RLS class: `none`; organization column: no.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `verified_answer_id` | UUID | no | no |  |
| `version_number` | INTEGER | no | no |  |
| `title` | VARCHAR(512) | no | no |  |
| `question` | TEXT | no | no |  |
| `answer_text` | TEXT | no | no |  |
| `tags` | VARCHAR(1024) | yes | no |  |
| `change_reason` | VARCHAR(255) | no | no |  |
| `changed_by_id` | UUID | yes | no |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | no |  |
| `id` | UUID | no | app | yes |

- Primary key: (id)
- Foreign keys:
  - `(changed_by_id) -> users.id ON DELETE SET NULL`
  - `(verified_answer_id) -> verified_answers.id ON DELETE CASCADE`
- Unique constraints:
  - `uq_verified_answer_versions_number: (verified_answer_id, version_number)`
- Check constraints:
  - `ck_verified_answer_versions_verified_answer_versions_number_positive: version_number >= 1`
- Indexes:
  - `idx_va_versions_answer: (verified_answer_id)`

### `verified_answers`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `title` | VARCHAR(512) | no | no |  |
| `question` | TEXT | no | no |  |
| `answer_text` | TEXT | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `tags` | VARCHAR(1024) | yes | no |  |
| `collection_id` | UUID | yes | no |  |
| `owner_id` | UUID | yes | no |  |
| `requires_citations` | BOOLEAN | no | app |  |
| `review_date` | DATE | yes | no |  |
| `expiry_date` | DATE | yes | no |  |
| `approved_by_id` | UUID | yes | no |  |
| `approved_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `published_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `deprecated_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `restored_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `rejection_note` | VARCHAR(2000) | yes | no |  |
| `source_message_id` | UUID | yes | no |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(approved_by_id) -> users.id ON DELETE SET NULL`
  - `(collection_id) -> collections.id ON DELETE SET NULL`
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(owner_id) -> users.id ON DELETE SET NULL`
  - `(source_message_id) -> chat_messages.id ON DELETE SET NULL`
- Check constraints:
  - `ck_verified_answers_verified_answers_status_allowed: status IN ('draft', 'pending_review', 'approved', 'published', 'archived', 'deprecated')`
- Indexes:
  - `idx_verified_answers_org_collection: (organization_id, collection_id)`
  - `idx_verified_answers_org_owner: (organization_id, owner_id)`
  - `idx_verified_answers_org_status: (organization_id, status)`

### `webhook_deliveries`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `webhook_id` | UUID | no | no |  |
| `organization_id` | UUID | no | no |  |
| `event_type` | VARCHAR(64) | no | no |  |
| `payload` | JSONB | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `http_status_code` | INTEGER | yes | no |  |
| `response_body` | TEXT | yes | no |  |
| `attempt_count` | INTEGER | no | app |  |
| `next_retry_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `error_message` | TEXT | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(webhook_id) -> webhooks.id ON DELETE CASCADE`
- Indexes:
  - `idx_webhook_deliveries_org_created: (organization_id, created_at)`
  - `idx_webhook_deliveries_org_id: (organization_id)`
  - `idx_webhook_deliveries_webhook_created: (webhook_id, created_at DESC)`
  - `idx_webhook_deliveries_webhook_id: (webhook_id)`

### `webhooks`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `name` | VARCHAR(256) | no | no |  |
| `description` | TEXT | yes | no |  |
| `url` | VARCHAR(2048) | no | no |  |
| `secret_prefix` | VARCHAR(32) | no | no |  |
| `secret_hash` | VARCHAR(64) | no | no |  |
| `encrypted_secret` | TEXT | yes | no |  |
| `encryption_key_id` | VARCHAR(128) | yes | no |  |
| `encryption_algorithm` | VARCHAR(64) | yes | no |  |
| `secret_fingerprint` | VARCHAR(64) | yes | no |  |
| `event_types` | JSONB | no | app |  |
| `status` | VARCHAR(16) | no | app |  |
| `retry_policy` | JSONB | no | app |  |
| `created_by_id` | UUID | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
- Indexes:
  - `idx_webhooks_org_id: (organization_id)`

### `workspace_portability_jobs`

RLS class: `strict`; organization column: yes.

| Column | Type | Null | Default | PK |
|---|---|---|---|---|
| `organization_id` | UUID | no | no |  |
| `created_by_user_id` | UUID | yes | no |  |
| `job_type` | VARCHAR(16) | no | no |  |
| `status` | VARCHAR(32) | no | app |  |
| `requested_sections` | JSON | no | app |  |
| `parameters` | JSON | no | app |  |
| `artifact` | JSON | yes | no |  |
| `artifact_filename` | VARCHAR(255) | yes | no |  |
| `artifact_mime_type` | VARCHAR(128) | yes | no |  |
| `artifact_size_bytes` | INTEGER | yes | no |  |
| `validation_errors` | JSON | no | app |  |
| `warnings` | JSON | no | app |  |
| `error_message` | TEXT | yes | no |  |
| `records_processed` | INTEGER | no | app |  |
| `records_failed` | INTEGER | no | app |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `expires_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `kind` | VARCHAR(16) | no | app+db |  |
| `stage` | VARCHAR(48) | yes | no |  |
| `progress` | JSON | yes | no |  |
| `archive_object_key` | VARCHAR(512) | yes | no |  |
| `archive_sha256` | VARCHAR(64) | yes | no |  |
| `format_version` | VARCHAR(16) | yes | no |  |
| `checkpoint` | JSON | yes | no |  |
| `cancel_requested_at` | TIMESTAMP WITH TIME ZONE | yes | no |  |
| `target_organization_id` | UUID | yes | no |  |
| `plan` | JSON | yes | no |  |
| `id` | UUID | no | app | yes |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | db |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | db |  |

- Primary key: (id)
- Foreign keys:
  - `(created_by_user_id) -> users.id ON DELETE SET NULL`
  - `(organization_id) -> organizations.id ON DELETE CASCADE`
  - `(target_organization_id) -> organizations.id ON DELETE SET NULL`
- Check constraints:
  - `ck_workspace_portability_jobs_kind_allowed: kind IN ('metadata_v1', 'full')`
  - `ck_workspace_portability_jobs_workspace_portability_jobs_artifact_size_non_negative: artifact_size_bytes IS NULL OR artifact_size_bytes >= 0`
  - `ck_workspace_portability_jobs_workspace_portability_jobs_records_failed_non_negative: records_failed >= 0`
  - `ck_workspace_portability_jobs_workspace_portability_jobs_records_processed_non_negative: records_processed >= 0`
  - `ck_workspace_portability_jobs_workspace_portability_jobs_status_allowed: status IN ('queued', 'running', 'validated', 'completed', 'failed', 'validation_failed', 'expired')`
  - `ck_workspace_portability_jobs_workspace_portability_jobs_type_allowed: job_type IN ('export', 'import')`
- Indexes:
  - `idx_workspace_portability_jobs_org_created: (organization_id, created_at)`
  - `idx_workspace_portability_jobs_org_status: (organization_id, status)`
  - `idx_workspace_portability_jobs_target_org: (target_organization_id)`

<!-- generated:schema:end -->

## Qdrant payload schema

Qdrant payload should duplicate important metadata for fast filtering.

```json
{
  "organization_id": "uuid",
  "user_id": "uuid",
  "document_id": "uuid",
  "chunk_id": "uuid",
  "filename": "employee_policy.pdf",
  "file_type": "pdf",
  "page_number": 4,
  "chunk_index": 12,
  "text": "Employees are entitled to...",
  "embedding_model": "text-embedding-3-small",
  "index_version": "v1",
  "created_at": "2026-05-07T10:00:00Z"
}
```
