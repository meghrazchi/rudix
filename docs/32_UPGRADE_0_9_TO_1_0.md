# Upgrade Guide: 0.9 to 1.0

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Draft (`1.0.0`). Each 1.0.0 work package writes its upgrade actions in the section
  it owns; the cumulative sections (marked `v100-A3`) were written by A3. Operator steps that
  need staging or production are listed, not done.
- `Last Updated`: 2026-11-29
- `Related Docs`: [CHANGELOG.md](./CHANGELOG.md),
  [29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md),
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md)

## Who this is for

Operators who run Rudix and are moving to release `1.0.0`, and integrators who use the public
API. No `0.x` release was tagged or deployed, so this guide is cumulative from `0.1.0`: it
lists everything a deployment made from any earlier commit needs to do.

<!-- v100-A3 cumulative -->

### Order of work

Every step cites the document or script it comes from; read that source before you run it.
Nothing here carries a timing figure, because none was measured for these steps.

1. Back up ([runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md)) and read the
   sections below.
2. Create the database roles and the connection URLs (Before you upgrade).
3. Fix the environment files (Configuration changes).
4. Run the Alembic upgrade (Database migrations), then deploy the new images.
5. Move row-level security from `soft` to `strict` and finish the operator data steps (After
   the upgrade).
6. Release engineers: check the version strings with `scripts/bump_version.py --check` at tag
   time (After the upgrade).

## Before you upgrade

<!-- v100-A3 cumulative -->
- **Database roles** ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md), "Database roles,
  pool, and PgBouncer"; `deploy/sql/provision_roles.sql`, `0.4.0`). Run the script as a
  superuser. It creates the application role `rudix_app`, which row-level security applies
  to, and `rudix_maintenance`, which bypasses it for cross-tenant jobs. Then set
  `DATABASE_URL` to `rudix_app` (API and workers), `DATABASE_MIGRATION_URL` to the owner role
  (Alembic only) and `DATABASE_MAINTENANCE_URL` to `rudix_maintenance` (beat tasks, scripts
  that cross organisations such as `scripts/vector_index.py` and
  `scripts/backfill_chunk_tenant.py`). Without these, isolation is not enforced by the
  database, because policies do not apply to the table owner
  ([06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md), "Row-level security").
- **Read replica and pooler (optional, `0.8.0`).** `DATABASE_REPLICA_URL` sends reporting
  routes to a replica while its lag is low ([12_EVALUATION_AND_MONITORING.md](./12_EVALUATION_AND_MONITORING.md)).
  With the `pooler` Compose profile, `PGBOUNCER_IMAGE` must be set and pinned
  (`deploy/scripts/check_deploy_env.sh`), and `DB_PGBOUNCER_MODE=true` is needed only when
  `DATABASE_URL` points at the pooler; `DATABASE_MIGRATION_URL` keeps the direct address
  ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md), "Profiles and COMPOSE_PROFILES").
- **Edge image (`0.8.0`).** `CADDY_IMAGE` must be set and pinned like `QDRANT_IMAGE`,
  `MINIO_IMAGE` and `RABBITMQ_IMAGE`; `deploy/scripts/check_deploy_env.sh` refuses an unpinned
  tag ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md), "Edge proxy, scaling, and
  environment parity"). Set `EDGE_MATOMO=on` only when you run the `analytics` profile.
- **SSO certificates.** Re-import the identity provider metadata, with its signing
  certificate, for every organisation that uses SAML. An organisation without a stored
  certificate answers `503 sso_certificate_missing` on the callback
  ([11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [30_IDENTITY_PROVIDER_SUPPORT_MATRIX.md](./30_IDENTITY_PROVIDER_SUPPORT_MATRIX.md); `0.9.0`).
- **MFA encryption key.** When `AUTH_MFA_ENABLED=true` in staging or production, the API
  refuses to start unless `AUTH_MFA_ENCRYPTION_KEY` or `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY`
  is set (`app/core/settings/account_security.py`). Set it before the first enrolment: a key
  change later needs the secrets re-encrypted, and an unreadable secret answers
  `503 mfa_unavailable`.
- **Containers run as non-root.** If you added a volume or bind mount to `api`, `worker` or
  `beat`, give it to uid 10001 once
  ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md), "Upgrading an existing host to
  non-root images").
- **Queues.** Classic queues stay the default (`CELERY_QUEUE_TYPE=classic`). Quorum queues
  are optional and need a cut-over to new queue names
  ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md), "Dead-letter
  queue and quorum cut-over"); a classic queue cannot be redeclared as quorum.
- **Worker pools** (`0.6.0`). The Compose files run one service per pool
  (`python -m app.workers.pools <ingest|graph|sync|eval|default>`; queues, concurrency and pool
  type come from `WORKER_POOL_<NAME>_*`), replacing the single worker service. Update any
  external process manager that starts workers by hand
  ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md), "Worker
  pools").
<!-- v100-D1 -->
- The performance sign-off (`R10-03`) is an operator step on the production topology:
  [roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md](./roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md) lists the
  runs (`RUDIX_LOAD_PROFILE=target` and `soak`, `ci/load/failure_injection.py`) and holds no
  result until they happen. The harness changes nothing in a deployment.
<!-- v100-D2 -->
- Release readiness: [roadmap/V1_0_0_RELEASE_READINESS.md](./roadmap/V1_0_0_RELEASE_READINESS.md) lists every
  exit criterion with its evidence or `operator: not yet done`; the support and incident process
  is [runbooks/SUPPORT_AND_INCIDENT_PROCESS.md](./runbooks/SUPPORT_AND_INCIDENT_PROCESS.md).

## Configuration changes

<!-- v100-A1 -->
- Delete `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` from every env file and secret
  store. Both were removed in `1.0.0`; a value still set is ignored and logs the startup warning
  `settings.removed_setting_present` (name only).
<!-- v100-B1 -->
- New, optional: `SSO_INITIATE_RATE_LIMIT_PER_IP_PER_MINUTE` (20) and
  `SSO_INITIATE_RATE_LIMIT_PER_ORG_PER_MINUTE` (300) limit `GET /auth/sso/{org}/initiate`
  (`429 rate_limit_exceeded`); raise them for a large organisation that signs in behind one
  NAT address. `BILLING_WEBHOOK_EVENT_RETENTION_DAYS` (90, minimum 7) sets the age after which
  the daily `billing.purge_webhook_events` task deletes `billing_webhook_events` rows; the beat
  schedule gains that task (default queue).
- Behaviour change: an SSO session satisfies an organisation's MFA requirement only in the
  organisation whose SSO signed the user in. Members who switch from an SSO organisation into
  another organisation with `mfa_required` past its grace period now have to enrol MFA there.
  SSO session rows written without `sso_organization_id` (by 0.9.0 processes that still serve
  SSO sign-ins and refreshes during a rolling deploy) count the session's own organisation as
  the SSO organisation, so they keep the exemption there and nowhere else.
- New MFA error: when a stored MFA secret cannot be decrypted (for example after changing
  `AUTH_MFA_ENCRYPTION_KEY` or its key id), MFA routes answer `503 mfa_unavailable` instead of
  `500`; restore the old key or reset the affected users.
- Just-in-time SSO users are now created with `provisioned_by = "sso"`. Users created by SSO
  before 1.0.0 keep `manual`: there is no reliable marker to backfill them.
<!-- v100-B2 -->
- Rebuild the backend image: `1.0.0` adds one backend dependency, `signxml==5.3.0` (SAML
  signature verification). Its dependencies (`lxml`, `cryptography`, `certifi`) were already
  locked, so no other package changes; the Dockerfile installs it from the hashed `uv.lock`
  (`uv sync --frozen`), and a development checkout needs `cd backend && make install`. An image
  built before this release cannot verify SAML responses.
- SAML behaviour: every 0.9.0 check is unchanged. In addition, a response with a `ds:Signature`
  anywhere other than directly under the Response or the Assertion is refused with the generic
  `400 invalid_saml_response` (audit reason `saml_signature_unexpected`). Configured IdP
  certificates stay pinned keys: an expired certificate still verifies, as in 0.9.0; rotate by
  configuring the new certificate next to the old one.
- New, optional: `SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS` (default `true`). Behaviour change:
  when an organisation's IdP signs in a member whose account belongs to another organisation
  (the user's home organisation, `users.organization_id`), that session now works only in the
  organisation whose SSO opened it, and it cannot enrol or remove MFA, regenerate recovery
  codes, or delete the account; those requests answer `403 sso_session_scope`. Such a member
  signs in with their own account (password or their home organisation's SSO) to use other
  organisations. Sessions opened by the home organisation's IdP and password sessions are
  unchanged. `false` restores the 0.9.0 behaviour; watch
  `rudix_auth_sso_session_scope_refusals_total` after the upgrade.
- Behaviour change: when two refreshes with the same refresh token run at the same time, the one
  that loses the rotation now answers `403 Refresh token reuse detected` and signs the user out
  everywhere, like a refresh with an already rotated token. A client that refreshes once at a
  time is unaffected.
- New, optional: `TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET` (default `true`). Behaviour
  change (security fix B2-13): `POST /team/members/{member_id}/set-password` now answers
  `403 foreign_identity` when the member's account belongs to another organisation (its home,
  `users.organization_id`); the password is global, so only the home organisation's
  administrators may set it. Refusals are audited (`team.member.password_set.refused`) and
  counted (`rudix_team_foreign_identity_refusals_total`). `false` restores the 0.9.0 behaviour
  and is not recommended.
<!-- v100-D2 -->
- Staging and production refuse to start with `AUTH_MFA_ENABLED` true (the default) and neither
  `AUTH_MFA_ENCRYPTION_KEY` nor `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` set. Add one to the env file
  or Secret before the upgrade; `deploy/scripts/check_deploy_env.sh` now reports it (error for
  production, warning for staging). Optional: `STATUS_PAGE_PROBES_ENABLED=true` (default false)
  lets the public status page degrade components from dependency probes (docs/12, "Status page
  probes (1.0.0)"); the response shape does not change.
<!-- v100-A3 cumulative -->
- **`RLS_ENFORCEMENT`** (`0.4.0`, `0.5.0`;
  [22_AUTHORIZATION_SYSTEM.md](./22_AUTHORIZATION_SYSTEM.md) section 11). Unset means `soft`
  in staging and production and `strict` in development and test. Set `soft` explicitly
  first, run for one soft-denial week watching `rudix_rls_soft_denials_total`, then move to
  `strict` (After the upgrade). `off` restores the pre-policy behaviour and is for old
  database dumps only.
- **Database timeouts** ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md), "Database roles,
  pool, and PgBouncer"; `0.4.0`). Set `DB_STATEMENT_TIMEOUT_MS` (the guide suggests `30000`
  for the API) and `DB_IDLE_IN_TRANSACTION_TIMEOUT_MS` (the guide suggests `60000`). Both are
  off at `0`, which is the default.
- **Frontend session** ([frontend/README.md](../frontend/README.md), "Token storage and route
  gate"; `0.7.0`). The access token is held in memory only and a reload restores it through
  the refresh endpoint. With `NEXT_PUBLIC_AUTH_PROVIDER=app` that defaults to
  `<NEXT_PUBLIC_API_URL>/auth/token/refresh`; set `NEXT_PUBLIC_AUTH_REFRESH_URL` only for
  another path or another provider (earlier 1.0.x builds needed it, and without it a reload
  signed the user out). Set
  `APP_AUTH_SESSION_HINT_COOKIE_DOMAIN` to the parent domain shared by the app and API hosts,
  wait one refresh-token lifetime, then set `RUDIX_ROUTE_GATE=enforce` on the frontend
  ([07_API_DESIGN.md](./07_API_DESIGN.md), "Session hint cookie").
- **Realtime events** (`0.7.0`): `REALTIME_EVENTS_ENABLED=true` turns on `GET /events/stream`
  and needs Redis ([07_API_DESIGN.md](./07_API_DESIGN.md), "Realtime events"). Off by default.
- **Redis cache split** (optional, `0.8.0`): `REDIS_CACHE_URL` moves cached values to a second
  instance; state keys stay on `REDIS_URL` (`app/clients/redis_client.py`).
- **Chunk search** (`0.6.0`): `KEYWORD_SEARCH_TENANT_COLUMN` is `auto` by default; set `on`
  only after the chunk backfill (After the upgrade)
  ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md), "Keyword
  search settings").
- **Qdrant alias** (optional, `0.6.0`): set `QDRANT_COLLECTION_ALIAS` only after
  `scripts/vector_index.py adopt` (After the upgrade).
- **Account and billing** (`0.9.0`). `EMAIL_PROVIDER` needs a real provider for verification
  and reset mail; `capture` is accepted only in development and test. `AUTH_MFA_ENABLED`
  needs the key in Before you upgrade. `BILLING_PROVIDER=none` (default) keeps usage-derived
  invoices; `stripe` needs `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET`, and startup
  refuses it without them ([11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  "Payments"). `SSO_SAML_REQUIRE_SIGNATURE=false` is refused outside development and test.
- **Metrics and tracing** (optional, `0.8.0`): `METRICS_REQUIRE_AUTH` with
  `METRICS_BEARER_TOKEN`, `WORKER_METRICS_ENABLED`, `TRACING_ENABLED` and
  `OTEL_EXPORTER_OTLP_ENDPOINT` ([25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md](./25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md)).
- **Deploy gate** (`0.8.0`): the repository variable `DEPLOY_BACKUP_GATE` is `ssh` until backup
  markers are fresh, then `marker` ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md),
  "Backup strategy").
- **Feature flags keep their defaults.** No quality-sensitive default changed
  ([03_RAG_WORKFLOW.md](./03_RAG_WORKFLOW.md), "Feature flag decisions (0.9.0)"); the
  deprecated `FEATURE_ENABLE_*` flags still work until `1.1.0`.

## Database migrations

<!-- v100-B1 -->
- Two migrations, both additive: `20261130_0001` (down `20261129_0003`) adds
  `auth_refresh_sessions.sso_organization_id` with a `NOT VALID` foreign key to
  `organizations` (`ON DELETE SET NULL`) and an index built concurrently, and copies
  `organization_id` into it for live SSO sessions (not revoked, not expired), so sessions opened
  before the upgrade keep the exemption in their own organisation. `20261130_0002` adds
  `billing_subscriptions.reconcile_attempted_at` and builds
  `idx_billing_webhook_events_received` concurrently. Both run before new code takes traffic;
  the concurrent index builds need no maintenance window.
- Downgrade (`alembic downgrade 20261129_0003`) drops the new columns and indexes. The
  recorded SSO organisations and reconcile attempts are lost, and the code must go back to
  0.9.0 with it: SSO sessions are then exempt in every organisation again, and the reconcile
  queue orders by `last_synced_at` only.
<!-- v100-D1 -->
- Data removal is optional, operator-run, and never part of the upgrade itself: no migration
  and no scheduled task drops anything. After a backup
  ([runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md)) you may drop a
  pre-partition `<table>_legacy_<yyyymm>` table with
  `scripts/partition_table.py drop-legacy` (docs/06, "Retention and partitioning") and retired
  Qdrant generations with `scripts/vector_index.py drop-retired` (docs/27, "Reindex and alias
  swap"). Both are dry runs by default, compare the old data with its replacement first, and
  cannot be undone once confirmed. No partition conversion has run in any `0.x`, so most
  deployments have no legacy table.
- `drop-retired` (and the opt-in beat task behind `VECTOR_INDEX_AUTO_DROP_RETIRED`) now
  refuses a retired generation unless the active one is verified, holds at least 98% of its
  points (`--min-ratio`), and was written or activated after the retirement. The CLI exits 1
  when it refuses a generation; scripts that ran it with `--yes` should check the exit code.
<!-- v100-A3 cumulative -->
- **All migrations since `0.1.0`.** The `0.1.0` state ends at revision `20260715_0001`. One
  `alembic upgrade head` applies the twelve revisions below, then B1's two above; the head
  is `20261130_0002` (also stated in
  [06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md)). Run it with `DATABASE_MIGRATION_URL`
  pointing at the owner role. The index migrations build indexes concurrently, so run them
  at low traffic and check for invalid indexes afterwards; a failed concurrent build is
  rebuilt by running the upgrade again. The schema is additive, and old application code
  ignores the new columns and tables, except where a downgrade note says otherwise.

  | Revision | Adds | Downgrade note (from the migration's own docstring) |
  |---|---|---|
  | `20261126_0001` | claim columns and a partial index on `documents` | drops the index and three columns; claim state is transient |
  | `20261127_0001` to `0003` | chat, document, connector, evaluation, webhook, membership, usage and audit indexes | drop the indexes; safe to leave in place |
  | `20261127_0004` | tenant policies on every table with `organization_id`, mode-aware | drops the policies, restores the 12-table policy of `20260715_0001` |
  | `20261127_0005` | `organization_governance_policies.audit_log_retention_days` | drops column and constraint; overrides set since are lost |
  | `20261128_0001` | `document_processing_stages`, `document_stage_artifacts` | drops both tables; runs in flight restart from the first stage |
  | `20261128_0002` | `outbox_messages`, vector index generation tables, chunk tenant and full-text columns | drops them; drain the outbox first or pending dispatches are lost |
  | `20261128_0003` | worker-path indexes, concurrent | drops the indexes |
  | `20261129_0001` | one-time tokens, `users.email_verified_at`, email event types | drops them; links stop working; before production use only |
  | `20261129_0002` | MFA factors, recovery codes, organisation login policy, session auth method | drops them; MFA enrolments are lost; before production use only |
  | `20261129_0003` | billing tables, plan stage limits | drops them; all billing state is lost; before production use only |

  Downgrade to a `0.x` code state is supported only to the revision that state expects
  (`alembic downgrade <revision>`), with the data loss in the right-hand column. Rehearse it
  on a copy first. `make migrate` runs `make check-revisions` first, and CI runs the migration safety check
  (`backend/scripts/check_migration_safety.py --all`).
- **Operator SQL and tasks that are not migrations** (run after the application is up):
  1. Row-level security `strict`: apply `deploy/sql/force_rls.sql` (regenerate with
     `backend/scripts/render_force_rls_sql.py`), then set `RLS_ENFORCEMENT=strict`. Rollback:
     `deploy/sql/unforce_rls.sql` and `RLS_ENFORCEMENT=soft`
     ([22_AUTHORIZATION_SYSTEM.md](./22_AUTHORIZATION_SYSTEM.md) section 11).
  2. Chunk tenant backfill, then `NOT NULL`: with `DATABASE_MAINTENANCE_URL` set, run the task
     `documents.chunks.backfill_tenant` or `backend/scripts/backfill_chunk_tenant.py`
     (`--dry-run` first) until `remaining=0`, then `deploy/sql/document_chunks_not_null.sql`
     (revert: `deploy/sql/document_chunks_not_null_revert.sql`); then set
     `KEYWORD_SEARCH_TENANT_COLUMN=on`
     ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md), "Chunk
     tenant backfill and NOT NULL"). Until then `document_chunks` is `pending` in the RLS list.
  3. Qdrant alias: `cd backend && .venv/bin/python scripts/vector_index.py adopt` registers
     the current collection as generation 1 and creates the alias; then set
     `QDRANT_COLLECTION_ALIAS` ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md),
     "Reindex and alias swap"). Without an alias nothing changes.
  4. Partitioning: no table is partitioned by any migration; converting one is an operator
     rehearsal ([06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md), "Retention and
     partitioning").

## Removed behaviour

<!-- v100-A1 -->
- `?token=` on `/chat/ws` is gone. Browsers already use `?ticket=` from `POST /chat/ws-ticket`;
  non-browser WebSocket clients must send an `Authorization: Bearer <credential>` header. A
  `?token=` handshake closes with `4401` (`query_token_removed`); watch
  `rudix_chat_ws_auth_total{method="query_token",outcome="rejected"}` after the upgrade.
- `CHAT_PIPELINE_V2` had no effect since `0.5.0`; nothing to replace.
- Kept with a removal version (docs/29 "Removed and kept in 1.0.0"): the two `501` scaffolds
  (`1.1.0`), the `detail` error alias (only in `/api/v2`), `NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ`,
  the seven `FEATURE_ENABLE_*` flags deprecated in `0.9.0`, `SSO_CALLBACK_TOKEN_IN_URL`, and
  `NEXT_PUBLIC_SENTRY_CLIENT=legacy` (all `1.1.0`).
<!-- v100-A2 -->
- Nothing public is removed by the contract review. `filename_query` (`GET /documents`) and
  `name_query` (`GET /collections`) keep working as deprecated aliases of `search` for all of
  `/api/v1`; responses to them carry `Deprecation` and `Link` headers (docs/29 "Deprecated
  parameters"). Integrators may switch to `search` at any time.
- API keys and service-account tokens now need `collections:read` to call
  `GET /collections` and `GET /collections/{collection_id}/documents` (no scope covered
  collections before).
<!-- v100-A3 cumulative -->
- Cumulative behaviour changes since `0.1.0` that an existing deployment can notice (the
  full list is in [CHANGELOG.md](./CHANGELOG.md)):
  - Chat: the legacy chat bodies are gone and one staged pipeline serves HTTP, SSE and
    WebSocket (`0.5.0`); the browser opens `/chat/ws` with a ticket, not the access token
    (`0.2.0`).
  - Access tokens are no longer stored in `localStorage` (`0.7.0`); a reload uses the refresh
    cookie, hence `NEXT_PUBLIC_AUTH_REFRESH_URL`.
  - Sign-in: email verification, password reset and optional MFA exist (`0.9.0`;
    [05_SEQUENCE_DIAGRAMS.md](./05_SEQUENCE_DIAGRAMS.md) sections 4 to 6).
  - Ingestion: a single task became a chain of stage tasks with an outbox (`0.6.0`); a
    deployment that scales by worker service name changes to the pool services.
  - Several `FEATURE_ENABLE_*` flags are deprecated and stay until `1.1.0`
    ([29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md)).
  - Settings that were removed: see `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` above.
    The startup warning `settings.removed_setting_present` names any removed variable still
    set.

## After the upgrade

<!-- v100-A2 -->
- Integrators that call collection operations with an API key or service-account token add
  the scope `collections:read` (reads) or `collections:write` (also changes; API keys only,
  since changes record the acting user) under Admin -> API keys or Admin -> Service accounts.
  Integrations that used a signed-in user's token keep working unchanged.
- Watch `rudix_deprecated_parameter_requests_total{route,parameter}` to find callers that
  still send `filename_query` or `name_query`.
<!-- v100-C1 -->
### Security review fixes (C1)

No migration, setting, or API shape changes. Check these after the upgrade:

- **Webhook receivers.** Test deliveries resolve the receiver host and refuse it when any
  address is not public (private, loopback, link-local and metadata, carrier-grade NAT,
  unique-local, IPv4-in-IPv6 forms), connect to the checked address, and never follow
  redirects. A receiver on an internal network, or behind a name that resolves to one, now
  fails with `Delivery blocked: The URL must point to a public host.` Ports below 1024 other
  than 80 and 443 are refused on create and update. Expose such receivers through a public
  endpoint. Refusals are counted in `rudix_egress_guard_blocked_total{target,reason}`.
- **Teams replies.** The reply goes only to a public `https` `serviceUrl` (checked and
  pinned the same way); anything else is logged as `delivery_target_blocked`.
- **Agent and MCP document tools.** They apply the document policy (grants, denies,
  collections, connector ACLs) for members, as the web app does; an integration that read a
  document the member cannot see in the UI now gets `authorization_failed`, and grounded
  answers without `document_ids` leave such documents out. For members,
  `search_documents.total` counts the visible rows of the page; page on the new
  `has_more` flag instead of comparing `offset` with `total`.
- **Graph context.** Graph-expanded chunks pass the citation filter; answers for members no
  longer draw on documents they cannot cite.
- **DOCX uploads and connector files.** Archives whose declared expansion exceeds the limits
  in docs/11 ("DOCX expansion limits") are refused with `400`; watch
  `rudix_upload_archive_limit_rejections_total{reason}` for false positives. Connector files
  whose malware scan fails are no longer stored when the scan policy is fail-closed
  (`MALWARE_SCAN_REQUIRED=true` in production); they are retried on their next change.
- **Strict RLS.** Invitation acceptance and the browser OAuth callback bind their tenant
  (`rudix_rls_resolved_tenant_bindings_total{path="invitation_accept"|"connector_oauth_callback"}`);
  the known gaps before `strict` in docs/22 are closed.
- **Agent tool budgets.** `AGENT_TOOL_MAX_INPUT_BYTES` now measures the raw tool arguments.
  Runs that passed very long questions through a tool may now get `budget_exceeded`;
  raise the setting if that was intended.
<!-- v100-D2 -->
- After the upgrade, if you enabled `STATUS_PAGE_PROBES_ENABLED`, check
  `rudix_status_probe_up{dependency}` and that `GET /api/v1/status` still reports `operational`.
<!-- coverage-round-1 -->
### Coverage round 1 fixes

No migration, setting, or API shape change ([07_API_DESIGN.md](./07_API_DESIGN.md)
"Behaviour fixes after 1.0.0 (coverage round 1)"). Check these after the upgrade:

- **Organisation writes.** `PATCH /organization` and `PATCH /organization/settings` now need
  the owner or admin role; other roles get `403`. An integration that renamed the
  organisation or toggled analytics with a member's or viewer's token (or an API key of
  such a user) must use an owner or admin instead. The settings UI already showed these
  forms to owners and admins only.
- **Document metadata.** `PUT /documents/{document_id}/metadata` answers `404` for a document
  outside the caller's organisation, and `POST /admin/metadata/bulk-set` reports such ids as
  skipped. Scripts that sent bulk updates with unknown ids or ids from another organisation
  now see them in `errors`.
- **Sessions.** `GET /auth/session` returns the same `session_id` as login and refresh (it
  used to return the token's `jti`). Clients that compared it with the login response now
  match; nothing else changes for tokens issued before the upgrade.
- **SharePoint and OneDrive.** Office and text files are converted to PDF by Graph on
  download; files Graph cannot convert (images, archives) are skipped instead of being
  stored under a PDF label. Expect such files to stop appearing as failed or quarantined
  uploads.
- **Slack install.** `POST /admin/bots/slack/oauth/start` always uses the configured callback
  URL (`BOT_SLACK_OAUTH_REDIRECT_URI`, or `<API_BASE_URL><API_PREFIX>/bots/slack/oauth/callback`)
  and no longer carries it in the signed OAuth state. Sending `redirect_uri` is still
  accepted when it equals that URL; any other value answers `400` with "Slack OAuth redirect
  URI must be the configured callback URL". The admin UI never sent it. Install links
  started before the upgrade still complete, using the configured URL.

<!-- v100-A3 cumulative -->

### Checks after the upgrade (cumulative)

- `alembic current` reports `20261130_0002` (one head, `alembic heads`).
- `GET /api/v1/health` and the readiness route answer; the API logs no
  `settings.removed_setting_present` warning, which would name a variable to delete.
- Row-level security: after the soft-denial week with no `rudix_rls_soft_denials_total`
  you cannot explain, apply `deploy/sql/force_rls.sql` and set `RLS_ENFORCEMENT=strict`
  ([22_AUTHORIZATION_SYSTEM.md](./22_AUTHORIZATION_SYSTEM.md) section 11,
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md)).
- Workers: each pool is up; `outbox.relay` and `ops.beat.heartbeat` run (the beat heartbeat
  alerts are in `infra/observability/`); the dead-letter queue is empty
  ([27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md)).
- Upload a small document and watch it reach `indexed`
  ([05_SEQUENCE_DIAGRAMS.md](./05_SEQUENCE_DIAGRAMS.md) section 1); ask a question and check
  its citations; open a chat WebSocket with a ticket and resume once.
- Sign in with a password, with MFA if enabled, and through SSO for one organisation;
  reload a page and confirm the session survives (the app and API must be the same site).
- Scrape `/metrics` with the bearer token and check the edge health from outside
  ([10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md)).
- The operator-only items that stay open until staging runs them are listed in the status
  sections of the plan files: [roadmap/V0_4_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_4_0_IMPLEMENTATION_PLAN.md)
  to [roadmap/V0_9_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_9_0_IMPLEMENTATION_PLAN.md), and
  [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md) for `1.0.0`.

### Release engineers: tag time

The version strings were set to `1.0.0` on `develop` on 2026-11-29 with
`python3 scripts/bump_version.py 1.0.0 --changelog`. At tag time,
`scripts/bump_version.py --check` must pass with the tag
([14_GITHUB_ACTIONS_CI_CD_PIPELINE.md](./14_GITHUB_ACTIONS_CI_CD_PIPELINE.md),
[26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md](./26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md)).

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
- 2026-11-28: B1 configuration changes and the two migrations.
- 2026-11-28: A3 cumulative sections: roles, RLS, timeouts, chunk backfill, alias adopt, keys, certificates, images, frontend session, all migrations since 0.1.0 with downgrade notes, checks, tag-time step (R10-06).
- 2026-11-29: coverage round 1 fixes (role checks on organisation writes, metadata `404`, session id, SharePoint conversion).
