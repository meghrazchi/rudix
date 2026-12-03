# v1.1.0 — Organization-Owned Model Keys: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [../12_EVALUATION_AND_MONITORING.md](../12_EVALUATION_AND_MONITORING.md),
  [../19_LOCAL_LLM_PROVIDER_INTEGRATION.md](../19_LOCAL_LLM_PROVIDER_INTEGRATION.md),
  [../07_API_DESIGN.md](../07_API_DESIGN.md)

## 1. Purpose

Each organization can use its own API key for OpenAI, Anthropic, or Google Gemini. Only the
organization's owner can see that a key exists, set it, rotate it, or delete it, and only for
their own organization. Every model call made for the organization (chat, embeddings, rerank,
graph extraction, agents, evaluations) uses that key, and is traced and costed against that
organization.

## 2. Decisions taken (recommended options; see overview section 5)

| Decision | Option taken | Fallback |
|---|---|---|
| D1 SDKs | Add `anthropic` and `google-genai` | Call both through their OpenAI-compatible endpoints with the existing `openai` SDK (fewer features: no `cache_control`, weaker tool calling) |
| D2 No key | Platform key when `PLATFORM_KEY_FALLBACK_ENABLED=true`; per-org switch `own_keys_only` | Block with a safe `provider_not_configured` error |
| D3 Langfuse | Shared project with organization tags, plus optional owner Langfuse keys | Shared project only |
| D4 Master key | Env key ring, MultiFernet, `key_id` per row | KMS envelope (interface left in place) |

## 3. Work packages

Merge order: R11-01 → R11-02 → R11-03 → R11-04 → (R11-05, R11-06 in parallel) → R11-07 →
R11-08 → R11-09 → R11-10 → R11-11 → R11-12.

### R11-01 — Credential cipher with rotation

Today `CredentialCipher` (`backend/app/domains/connectors/services/credential_crypto.py`)
decrypts with one key.

- Move the cipher to `backend/app/shared/crypto/credential_cipher.py`; keep a re-export at the
  old path so connectors, bots, and MFA keep working.
- Add a key ring: `MODEL_CREDENTIAL_ENCRYPTION_KEYS` (comma-separated `key_id:fernet_key`,
  first entry encrypts, all entries decrypt). Settings in
  `backend/app/core/settings/ai_providers.py`.
- `encrypt()` returns `(ciphertext, key_id, algorithm, fingerprint)`; `decrypt()` selects the
  key by `key_id` and raises a typed `CredentialKeyUnavailableError` when it is missing.
- Production and staging refuse to start when model credentials exist and the key ring is
  empty (`backend/app/core/settings/validators`), and never fall back to `app_auth_secret`.
- Script `backend/scripts/rotate_model_credentials.py`: re-encrypts rows under the first key,
  idempotent, batch size from an argument, reports counts only.
- Tests: round trip, decrypt with an older key, missing key error, rotation script idempotency,
  startup validation.

### R11-02 — Credential storage

- Model `OrgProviderCredential` in `backend/app/models/provider_credential.py`, table
  `org_provider_credentials`:

  | Column | Type | Note |
  |---|---|---|
  | `id` | UUID PK | |
  | `organization_id` | UUID FK, indexed | RLS key |
  | `provider` | enum `openai`, `anthropic`, `gemini` | String column with a check; new providers need no migration of data |
  | `label` | varchar(80) | Owner's name for the key |
  | `encrypted_secret` | Text | Never selected by list queries |
  | `encryption_key_id`, `encryption_algorithm` | varchar | |
  | `secret_fingerprint` | varchar(64) | HMAC, for "same key" detection |
  | `secret_last4` | varchar(4) | Display only |
  | `base_url` | varchar, nullable | Only for allowlisted hosts (R11-09) |
  | `status` | enum `active`, `invalid`, `revoked` | `invalid` after an auth failure |
  | `last_verified_at`, `last_used_at`, `last_error_code` | | `last_used_at` updated at most once per hour |
  | `version` | int | Incremented on rotate |
  | `created_by_id`, `updated_by_id`, timestamps | | |

  Unique index `(organization_id, provider)` where `status != 'revoked'`.
- Model `OrgProviderCredentialEvent` (`org_provider_credential_events`): append-only history
  (`set`, `rotated`, `verified`, `verification_failed`, `revoked`, `marked_invalid`), with
  actor, version, fingerprint, and no secret material.
- Column `own_keys_only` (bool, default false) on `org_model_provider_settings`.
- Alembic migration with downgrade; both tables registered for RLS like the other tenant
  tables. Data safety: additive; downgrade drops only the new tables and column.
- Repository `backend/app/domains/model_provider/repositories/credential_repository.py`:
  `get_active(org, provider)` returns the encrypted row; list queries defer
  `encrypted_secret`.
- Tests: uniqueness, RLS (another organization's session sees no rows), deferred secret column.

### R11-03 — Owner-only permissions

- `backend/app/models/permissions.py`: add `model_credentials:view` and
  `model_credentials:manage`; grant both to `owner` only. Custom roles (F162) cannot be
  granted them (validated in the custom-role service).
- `frontend/src/lib/use-permissions.ts`: mirror the two permissions for `owner`.
  `backend/tests/test_frontend_role_permission_mirror.py` already fails on drift.
- Dependency `require_owner_permission(PermissionType.model_credentials_manage)` in
  `backend/app/interfaces/http/dependencies`: checks the permission and that the membership
  role is `owner` (defence in depth against a mis-granted permission).
- Service accounts and API keys can never hold these permissions (rejected at token creation
  and at request time).
- Tests: owner allowed; admin, developer, member, viewer, billing_admin, service account, and
  API key denied with `403`; custom role cannot be created with either permission.

### R11-04 — Provider protocol extension

`ChatCompletionRequest` (`backend/app/domains/ai/providers/protocols.py`) carries one prompt
and one system message today.

- Add optional fields, all defaulting to today's behaviour: `messages` (list of role and
  content parts), `tools` (list of `ProviderToolSpec`), `tool_choice`, `cache_hints` (list of
  breakpoints), `response_schema`.
- `ChatCompletionResult` gains `tool_calls`, `stop_reason`, `cached_input_tokens`,
  `cache_write_tokens`.
- `ProviderCapabilities` in `capability_registry.py` gains `native_tools`, `prompt_caching`,
  `json_schema_output`, `max_context_tokens`, `supports_embeddings`.
- Existing adapters accept the new fields and ignore what they do not support, so callers do
  not branch on provider.
- Tests: contract tests that every adapter passes (`backend/tests/test_provider_contract.py`),
  run against recorded fixtures, no network.

### R11-05 — Anthropic adapter (needs D1)

- `backend/app/domains/ai/providers/anthropic/adapter.py` and `streaming.py`:
  `AnthropicChatProvider` on the Messages API. System message as a top-level field, JSON mode
  through a tool-forced schema, streaming deltas mapped to the existing stream events, usage
  mapped including cache read and write tokens, `cache_control` from `cache_hints`.
- Error mapping to `errors.py` types: auth (marks the credential `invalid`), rate limit
  (honours `retry-after`), overloaded, context length, content filter.
- No embeddings: capability `supports_embeddings=false` (R11-08 handles it).
- Model catalogue entries in the capability registry come from settings, not code constants.
- Tests: request mapping, streaming, tool-call mapping, error mapping, usage mapping.

### R11-06 — Gemini adapter (needs D1)

- `backend/app/domains/ai/providers/gemini/adapter.py`: `GeminiChatProvider` and
  `GeminiEmbeddingProvider`. System instruction, JSON schema output, streaming, function
  calling, usage metadata including cached content tokens, safety-block mapping to the
  content-filter error.
- Embedding dimensions are read from the model catalogue and stored with the index (R11-08).
- Tests: same set as R11-05, plus embedding batch and dimension checks.

### R11-07 — Organization-aware provider resolution

The factory is a process-wide cache keyed by provider name
(`backend/app/domains/ai/providers/factory.py`).

- `ProviderContext(organization_id, task_type, request_id)`; new entry points
  `get_chat_provider_for(ctx, provider_key)` and `get_embedding_provider_for(ctx, provider_key)`.
- `CredentialResolver` (`backend/app/domains/ai/providers/credential_resolver.py`):
  1. active org credential for the provider;
  2. else the platform key, when `PLATFORM_KEY_FALLBACK_ENABLED` and not `own_keys_only`;
  3. else `ProviderNotConfiguredError` (safe message, no provider detail).
  Returns the secret and `credential_source` (`organization` or `platform`).
- Client cache: LRU keyed by `(organization_id, provider, credential version)`, max size and
  TTL from settings, entry dropped on rotate or revoke through the existing org-versioned
  cache invalidation (`backend/app/core/cache_invalidation.py`). Decrypted secrets live only
  inside the client object.
- Wire every caller (each gets the organization from its existing context):
  `LLMService.generate_answer`, `aux_llm.resolve_aux_route`, `rerank_service`,
  `embedding_service`, `query_retrieval_service`, `provider_proxies`,
  `entity_extraction_service`, `relation_extraction_service`, agent tools
  (`document_intelligence_tools.py`), evaluation worker, diagnostics endpoints.
  `default_provider_factory.get_*` without a context stays for scripts and tests and logs a
  deprecation warning in application code paths.
- Apply stored settings that are ignored today: `OrgModelProviderSettings.disabled_models`
  and `fallback_model`, and `check_provider_governance` (F225) before every resolution;
  add `anthropic` and `gemini` to `_CLOUD_PROVIDER_KEYS`.
- `ResilientChatProvider` circuit breakers become per `(organization, provider, model)` for
  org credentials, so one organization's bad key cannot open the breaker for others.
- An auth failure with an org credential sets `status=invalid`, records an event, emails the
  owner (F251 template), and does not silently fall back to the platform key.
- Tests: resolution order, `own_keys_only`, cache invalidation on rotate, breaker isolation,
  governance block, a cross-organization test proving organization A's call never uses
  organization B's key.
- As built: the switch is `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` (F159 flag
  `org_model_credentials`; an org override can only turn it off while the env switch is on, so
  R11-12 decides how per-org opt-in works). Callers are wired through the tenant context: the
  factory's providers resolve the organization on every call, so the listed callers need no code
  change; `get_*_for(ctx)` binds one organization explicitly. `ProviderContext` holds the
  organization, task type, and request id; the credential source travels in `PreparedCall` and
  `ResolvedCredential`. An `invalid` key blocks the provider until replaced. `disabled_models`
  applies to chat only. The credential's `base_url` is ignored until R11-09's allowlist exists.
  `ProviderFactory.drop_org_clients` is the hook for R11-09's rotate and revoke.

### R11-08 — Embeddings and index consistency

Vectors from different embedding models cannot be mixed in one index.

- The organization's embedding provider and model are part of the index identity
  (`embedding_model`, `index_version` already travel with chunks).
- Changing the embedding provider or model creates a new index generation and a re-embed job
  on the existing reindex queue; the old generation serves queries until the new one is
  complete, then is retired.
- Anthropic has no embeddings: an organization whose only key is Anthropic uses the platform
  embedding key (when allowed) or must add an OpenAI or Gemini key; the settings page states
  which.
- Query-time embedding uses the generation's model, never the "current" setting mid-migration.
- Tests: generation switch, mixed-state queries, missing-embedding-provider message.
- As built: generations are per organization (`org_embedding_generations`,
  `org_embedding_generation_documents`, migration `20261202_0001`, strict RLS), because the
  R06-08 generations are global and serve every organization. An organization without a row
  uses the platform index unchanged. Collections are shared per identity
  (`{QDRANT_COLLECTION}_org_{provider}_{model}_d{size}`) and always filtered by organization.
  The owner endpoints are `GET`/`PUT /admin/vector-index/embedding` (owner permissions from
  R11-03, `404` while the flag is off); R11-11 renders them on the settings page. The re-embed
  job is `vector_index.org_build` on the reindex queue (dispatched through the outbox); the
  building generation is not dual-written by ingestion, instead a re-ingested document loses
  its row and the job redoes it. OpenAI embedding dimensions come from the new
  `OPENAI_EMBEDDING_MODELS` catalogue (settings, like Gemini's). A first switch removes the
  organization from the platform index (rows, build walk, totals, verify), and its platform
  points are purged after `ORG_EMBEDDING_RETIRE_GRACE_SECONDS`. Reads gate on the env switch
  only, so turning it off after a switch needs a reindex of that organization (docs/03).

### R11-09 — API and security controls

Router `backend/app/interfaces/http/model_credentials.py`, prefix `/model-credentials`, every
route behind R11-03:

| Method | Path | Behaviour |
|---|---|---|
| `GET` | `` | List: provider, label, last4, status, `last_verified_at`, `last_used_at`, version. Never the secret. |
| `PUT` | `/{provider}` | Set or rotate. Body: `api_key`, `label`, optional `base_url`. Verifies before storing (see below). |
| `POST` | `/{provider}/verify` | Re-verify the stored key. |
| `DELETE` | `/{provider}` | Revoke; clients dropped from the cache. |
| `GET` | `/events` | Credential history, paginated. |
| `PATCH` | `/policy` | `own_keys_only`. |

- No endpoint, export, troubleshooting bundle (F329), or admin view returns or logs a secret.
  `AuditLogService.sanitize_metadata` already redacts key-like values; add provider key
  patterns (`sk-`, `sk-ant-`, `AIza`) to the redaction patterns and to the log filter.
- Verification makes one minimal call (list models or a one-token completion) with a short
  timeout; failures return a safe reason code (`invalid_key`, `insufficient_quota`,
  `network`), not the provider's message.
- `base_url` only from `MODEL_PROVIDER_ALLOWED_HOSTS`; the existing SSRF guard (F166) rejects
  private, loopback, and link-local targets. Default provider hosts need no `base_url`.
- Rate limit on `PUT` and `verify` (per organization), and re-authentication (password or
  MFA step-up when enabled) within the last 10 minutes for `PUT` and `DELETE`.
- Audit events through constants in `backend/app/domains/admin/audit_events.py`:
  `model_credential.set`, `.rotated`, `.verified`, `.verification_failed`, `.revoked`,
  `.marked_invalid`, `.policy_changed`; metadata holds provider, version, fingerprint prefix.
- Schemas in `backend/app/domains/model_provider/schemas/credentials.py`; the request model
  uses `SecretStr` so validation errors never echo the key.
- Tests: success, validation failure, authorization failure for every non-owner role,
  cross-organization isolation, redaction (key absent from logs, audit rows, error bodies,
  OpenAPI examples), SSRF rejection, rate limit.

- As built: the request model uses `SecretStr`, but Pydantic still echoes the rejected input in
  validation errors, so the shared validation handler now masks secret-named fields, secret keys
  of an echoed body, and provider key shapes on every route. Re-authentication reuses the MFA
  step-up when it applies to the owner and otherwise uses a new password check
  (`POST /auth/reauthenticate`, single-use token purpose `reauth`, migration `20261203_0001`);
  SSO-only owners without a password need MFA, and Clerk/Supabase principals are exempt as for
  the step-up. Verification lists one page of models (no tokens); reason codes add
  `provider_error` and, for re-verify, `credential_unavailable`. `PUT` and `verify` share one
  per-organization budget (`RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS`). The events endpoint pages
  with `limit`/`offset`. Owners are emailed on set, rotate, and revoke (F251
  `security_alert`). A stored `base_url` is now used by organization clients and rechecked
  against the allowlist when a client is built. An admin's F152 reset keeps `own_keys_only`.
  Setting a key does not consult F225 governance (a governed organization's key simply cannot
  be used at call time).

### R11-10 — Tracing and cost per organization

- One entry point `trace_llm_call(...)` in `backend/app/core/langfuse_tracer.py`, used by
  every model call (chat generation, aux stages, rerank, embeddings, graph extraction, agent
  tools, evaluation judge). Fields: organization, hashed user, provider, model, task type,
  `credential_source`, tokens (input, output, cached), cost, latency, error code.
- Optional per-org Langfuse: columns for an encrypted Langfuse public and secret key and host
  on a new `org_observability_settings` table, owner-only endpoints under
  `/model-credentials/observability`, host allowlisted. A small client pool keyed by
  organization; redaction mode and sampling keep the platform settings as the minimum (an
  organization can redact more, not less).
- Cost rates per provider and model in a `model_price_catalog` setting (JSON, overridable per
  deployment), replacing the OpenAI-only env rates; `cost_metadata` on a profile still wins.
- `UsageEvent` gains `credential_source` and `cached_input_tokens`; the usage dashboard
  (F153) and provider observability (F228) show a per-provider and per-source breakdown.
- Prometheus: `rudix_llm_requests_total{provider,task_type,credential_source,outcome}` (no
  organization label; cardinality).
- Tests: every call site emits one trace with `credential_source`; per-org client routing;
  redaction floor; cost from the catalogue.

- As built: `trace_llm_call` and its trace record live in `backend/app/core/llm_call_tracing.py`
  (re-exported from `langfuse_tracer.py`); chat calls are traced in `ResilientChatProvider`
  and embeddings by `@traced_embedding` on the OpenAI, local, and Gemini adapters, with the task
  type and user carried by a context variable (`llm_task`) set at each call site. A call refused
  by an open breaker makes no model call and is not traced. The metric is the new
  `rudix_llm_calls_total` because `rudix_llm_requests_total` already exists with other labels
  (renaming them would break dashboards and alerts). The catalogue is `MODEL_PRICE_CATALOG`
  and the OpenAI env rates stay as the fallback rather than being removed (backward
  compatibility). The organization Langfuse API is gated by `LANGFUSE_ORG_PROJECTS_ENABLED`, not
  by the organization-key flag, so it can be rolled out on its own. `credential_source` can also
  be `mixed` (one usage row covering calls on both kinds of key). The breakdown fields are in
  the API only; the frontend renders them in R11-11.

### R11-11 — Frontend

- Page `frontend/src/app/(app)/admin/model-keys/page.tsx`, component
  `frontend/src/components/admin/AdminModelKeysPage.tsx`, client
  `frontend/src/lib/api/model-credentials.ts`, Zod schema
  `frontend/src/lib/schemas/model-credentials.ts`.
- One card per provider: status badge, label, `••••last4`, last verified, last used, actions
  (set, rotate, verify, remove). The key input is write-only, masked, never re-populated,
  excluded from form persistence and from error reporting breadcrumbs.
- States: loading, empty, error, forbidden (non-owners see the standard forbidden state and
  no navigation entry), rate limited, verification failed with the reason code.
- "Use only our own keys" switch with an explanation of what stops working without a key.
- Existing model provider page and model profiles get `anthropic` and `gemini` in the provider
  list, and show which key (organization or platform) a profile will use.
- i18n keys in all four locales.
- Tests: Vitest for the page, forms, and role gating; Playwright for the owner flow and for an
  admin being refused.

### R11-12 — Documentation and rollout

- New `docs/36_ORGANIZATION_MODEL_KEYS.md` (architecture, threat model, rotation runbook,
  operator settings); update `docs/README.md`, `docs/07_API_DESIGN.md`,
  `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, `docs/12_EVALUATION_AND_MONITORING.md`,
  `.env.example`, `backend/README.md`, `frontend/README.md`, `docs/CHANGELOG.md`.
- Feature flag `org_model_credentials` (F159): off by default; when off, the API returns
  `404` and resolution uses the platform key exactly as today.
- Rollout: enable for one internal organization, verify traces and usage rows, then enable
  per organization.

## 4. Threat model (what the tests must prove)

| Threat | Control | Package |
|---|---|---|
| Another organization reads or uses a key | RLS, org-scoped resolver and cache key, isolation tests | R11-02, R11-07 |
| An admin or member reads or changes a key | Owner-only permission plus role check | R11-03 |
| Key leaks through logs, traces, audit, errors, exports | Write-only API, `SecretStr`, redaction patterns, tests that grep outputs | R11-09 |
| Database dump exposes keys | Encryption at rest, key ring outside the database | R11-01 |
| Stolen session sets a key | Step-up re-authentication, rate limit, audit, owner email on change | R11-09 |
| Key sent to an attacker's host | Host allowlist and SSRF guard | R11-09 |
| A bad key degrades other tenants | Per-org breaker, no silent platform fallback | R11-07 |
| Document text steers a model to reveal a key | Keys are never in prompts or tool results | R11-07 |

## 5. Exit criteria

- An owner can set, verify, rotate, and remove a key for each of the three providers; no other
  role can, and no API response contains a key.
- Every model call for an organization with a key uses that key; the trace and the usage row
  say `credential_source=organization`.
- A chat question answers through OpenAI, Anthropic, and Gemini with citations validated.
- With the flag off, behaviour and payloads match `1.0.0`.
- Isolation, redaction, and guardrail test markers pass; coverage gates hold.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Provider differences in JSON output break citation parsing | Contract tests per adapter; schema-forced output where supported; the existing repair path |
| Embedding provider change forces a large re-embed | Generations (R11-08), progress shown to the owner, platform key for embeddings as an option |
| Key ring misconfiguration locks out all organizations | Startup validation, `CredentialKeyUnavailableError` surfaced as a health warning, rotation runbook |
| Per-org client cache grows without bound | LRU size and TTL settings, metric for cache size |

### R11-12 as-built note: per-organization opt-in

Decision: no code change. `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` is the master switch and the
default for organizations without an F159 override, so staged rollout creates explicit `false`
overrides for every organization before the switch is turned on, then flips organizations to
`true` one at a time. See docs/36_ORGANIZATION_MODEL_KEYS.md.
