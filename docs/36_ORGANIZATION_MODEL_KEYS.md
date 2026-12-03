# 36 — Organization Model Keys

## Objective

Describe how an organization owner brings their own OpenAI, Anthropic, or Gemini key to Rudix:
the architecture, the threat model and its controls, the rotation runbook, the operator
settings, and the rollout steps. Detail lives in the linked docs; this page is the entry point.

## Summary

- Off by default (`FEATURE_ENABLE_ORG_MODEL_CREDENTIALS=false`). The environment switch is the
  default for every organization; the F159 flag `org_model_credentials` can override it per
  organization, and an organization without an override inherits the environment value. The
  override is operator-only: only `backend/scripts/org_model_credentials_flag.py` sets it; the
  organization admin feature-flag API refuses it with `403`. With the
  switch off (or an organization override of `false`),
  `/model-credentials` and `/admin/vector-index/embedding` return `404` and every model call uses
  the platform key exactly as in `1.0.0`.
- Only the organization owner can set, rotate, verify, or remove a key. Admins and members cannot,
  and no response ever contains a key (`last4` only).
- Every chat and embedding call resolves the key from its own organization. Traces, metrics, and
  `usage_events` record `credential_source` (`organization` or `platform`).

## Architecture

| Part | Where | Notes |
|---|---|---|
| Key ring and cipher | `app/shared/crypto/credential_cipher.py` | `MODEL_CREDENTIAL_ENCRYPTION_KEYS`; first entry encrypts, all decrypt |
| Storage | `org_provider_credentials`, `org_provider_credential_events` | Strict RLS, secret column deferred, rows revoked not deleted |
| Resolution | `app/domains/ai/providers/credential_resolver.py` | Organization key, else platform key (`PLATFORM_KEY_FALLBACK_ENABLED`, `own_keys_only`), else `provider_not_configured` |
| Adapters | `app/domains/ai/providers/` | OpenAI, Anthropic, Gemini, local, and the hosted rerank endpoint (provider `rerank`, R12-03) (docs/19) |
| Embedding index identity | `org_embedding_generations` | Provider, model, and size define the index (docs/03) |
| Owner API | `/model-credentials` | docs/07; re-authentication for set and remove |
| Owner UI | `/admin/model-keys` | frontend/README.md |
| Tracing and cost | `trace_llm_call`, `MODEL_PRICE_CATALOG` | docs/12 |

## Threat model

| Threat | Control |
|---|---|
| Another organization reads or uses a key | Strict RLS, organization-scoped resolver, client cache keyed by organization, provider, credential id and key version |
| An admin or member reads or changes a key | Owner-only permission plus role check; `404` while off |
| An owner or admin turns the feature on for their own organization | `org_model_credentials` is operator-only: the admin feature-flag API returns `403` for it; only the maintenance script (BYPASSRLS session, audited) sets it |
| Key leaks through logs, traces, audit, errors, exports | Write-only API, `SecretStr`, key-shape masking in logs, audit, Sentry, and validation errors |
| Database dump exposes keys | Encryption at rest; the key ring lives in the secret manager, not the database |
| Stolen session sets a key | Re-authentication within ten minutes, per-organization rate limit, audit, email to every owner |
| Key sent to an attacker's host | `MODEL_PROVIDER_ALLOWED_HOSTS`, https only, public addresses only |
| A bad key degrades other tenants | Per-organization breaker; a rejected key is marked `invalid` with no silent platform fallback |
| Document text steers a model to reveal a key | Keys never enter prompts, tool results, or retrieved context |

Controls in detail: docs/11 (model credentials, resolution, key API).

## Operator settings

| Setting | Default | Purpose |
|---|---|---|
| `MODEL_CREDENTIAL_ENCRYPTION_KEYS` | empty | Key ring `key_id:fernet_key,...`; required before any key is stored |
| `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS` | `false` | Master switch |
| `PLATFORM_KEY_FALLBACK_ENABLED` | `true` | Organizations without a key use the platform key |
| `PROVIDER_CLIENT_CACHE_MAX_SIZE`, `PROVIDER_CLIENT_CACHE_TTL_SECONDS` | `256`, `3600` | Per-process client cache |
| `MODEL_PROVIDER_ALLOWED_HOSTS` | empty | Hosts an owner may use as `base_url` |
| `MODEL_CREDENTIAL_VERIFY_TIMEOUT_SECONDS` | `10` | One-call verification timeout |
| `RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS` | `10` | Set and verify limit per organization per rate-limit window; removing a key falls under the general admin rate limit |
| `AUTH_REAUTH_TTL_SECONDS` | `600` (allowed range 60 to 600) | Re-authentication token lifetime |
| `MODEL_PRICE_CATALOG` | empty | Price per provider and model for cost |
| `LANGFUSE_ORG_PROJECTS_ENABLED`, `LANGFUSE_ORG_ALLOWED_HOSTS` | `false`, empty | Per-organization Langfuse project |
| `OPENAI_EMBEDDING_MODELS`, `ORG_EMBEDDING_RETIRE_GRACE_SECONDS` | see `.env.example` | Embedding choices and old-index retirement |

All are listed in `.env.example` (some, such as `AUTH_REAUTH_TTL_SECONDS` and
`DATABASE_MAINTENANCE_URL`, as commented-out examples). Production and staging refuse to start when
organization keys exist and the key ring is empty.

## Rotation runbook (encryption key ring)

1. Generate a key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
2. Put the new entry first in `MODEL_CREDENTIAL_ENCRYPTION_KEYS` and keep the old entries
   (`new_id:NEWKEY,old_id:OLDKEY`). Deploy the API and workers.
3. Re-encrypt: `python scripts/rotate_model_credentials.py --batch-size 100` inside the API
   container. It needs `DATABASE_MAINTENANCE_URL` (BYPASSRLS), is idempotent, and prints counts
   only.
4. Repeat until it reports `failed=0 remaining=0`.
5. Remove the old entry and deploy again.

If a ring entry is lost, decryption of its rows fails with a safe error and the provider reports
`provider_not_configured`; restore the entry from the secret manager. If the ring is believed
compromised, rotate as above, then ask owners to rotate their provider keys with the provider
(docs/runbooks/DR_CREDENTIAL_COMPROMISE.md).

## Owner key rotation and removal

Owners rotate a key with `PUT /model-credentials/{provider}` (or the `/admin/model-keys` page): the
new key is verified first and stored only if the provider accepts it. A rotate bumps `version`, so
cached clients are dropped. Removing a key revokes it; the organization then uses the platform key
unless `own_keys_only` is set, in which case calls fail with `provider_not_configured`.

## Rollout

The F159 flag `org_model_credentials` is operator-only. Set it with
`backend/scripts/org_model_credentials_flag.py` inside the API container; it uses the
maintenance session (`DATABASE_MAINTENANCE_URL`, BYPASSRLS) to reach every organization, is
idempotent, prints counts only (`created=… updated=… cleared=… unchanged=… missing=…`), and
writes an audit row per change (`admin.feature_flag.override.set` or `.cleared`, no user,
`source=operator_script`). The organization admin API (`PUT`/`DELETE
/admin/feature-flags/org_model_credentials`) returns `403` for owners and admins.

1. Prerequisites: migrations through `20261203_0002` applied, key ring set in the secret
   manager, `DATABASE_MAINTENANCE_URL` configured, `MODEL_PROVIDER_ALLOWED_HOSTS` decided.
2. Keep every existing organization off:
   `python scripts/org_model_credentials_flag.py seed --all-existing` (creates a `false`
   override where none exists; an existing override is left as it is). Run it until it reports
   `created=0`. Decision: there is no separate per-organization opt-in default in code, so an
   organization without an override inherits the environment value. Turning the environment
   switch on without these overrides enables the feature for all organizations at once.
3. Set `FEATURE_ENABLE_ORG_MODEL_CREDENTIALS=true` on API and workers. Organizations with a
   `false` override stay on the platform keys. Organizations created later inherit `true`, so
   run `seed --organization-id <id>` for each new organization (or `seed --all-existing` again)
   until they are ready.
4. Turn one internal organization on:
   `python scripts/org_model_credentials_flag.py seed --organization-id <id> --value true`. Have
   its owner add a key for each provider, run a chat question per provider, and confirm in
   Langfuse and `usage_events` that `credential_source=organization` and the cost is plausible.
5. Verify the isolation, redaction, and guardrail test markers and that no key shape appears in
   logs.
6. Turn organizations on per request with `seed --organization-id <id> --value true`.
   Rollback: `seed --organization-id <id> --value false` (the script's commit drops the
   organization's cached flags, so calls return to the platform key at once; stored keys stay
   encrypted and unused), or turn the
   environment switch off for everyone. `clear --organization-id <id>` or `clear --all-existing`
   removes overrides, so those organizations inherit the environment switch again.

## Related docs

- docs/07_API_DESIGN.md — `/model-credentials`, `/admin/vector-index/embedding`
- docs/03_RAG_WORKFLOW.md — organization embedding generations
- docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md — security controls
- docs/12_EVALUATION_AND_MONITORING.md — tracing, metrics, cost
- docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md — adapters and resolution
- docs/roadmap/V1_1_0_IMPLEMENTATION_PLAN.md — plan and decisions
