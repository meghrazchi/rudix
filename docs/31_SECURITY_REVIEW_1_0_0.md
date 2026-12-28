# Security Review 1.0.0

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Draft (`1.0.0`, R10-04). The B2 and C1 sections are filled and their findings
  listed; the external penetration test is an operator step.
- `Last Updated`: 2026-11-29
- `Related Docs`: [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [SECURITY.md](./SECURITY.md),
  [29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md),
  [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md)

## Purpose

The internal security review that release `1.0.0` (general availability) requires. It records
what was reviewed, how, and every finding with its severity, status, owner, and target
version. Critical and high findings are fixed before the release, each with a regression test;
medium and low findings are listed with an owner and a target version.

**Disclosure rule.** An open finding is described by its area, severity, owner, and target
version only. It never includes exploitable detail: no reproduction steps, payloads, affected
parameters, or proof of concept. Details stay in the private channel described in
[SECURITY.md](./SECURITY.md) until the fix has shipped. A fixed finding may name the class of
issue and its regression test.

## Scope and method

Each area section below lists its scope, the files read, the suites run, and the result. The
method was a code review against the questions in the scope line, the existing suites, and a
regression test for every fix. Areas: authentication,
MFA, SSO and SCIM, payments webhooks, secrets handling (B2); tenant isolation, uploads,
prompt injection, MCP and agent tools, egress (C1).

## Severity scale

| Severity | Definition |
|---|---|
| critical | Exploitable without authentication or across organisations: data from another tenant, account takeover, remote code execution, or exposure of secrets. Blocks the release. |
| high | Exploitable by an authenticated user to exceed their role or scope, bypass MFA or a policy, or reach private documents they cannot see; or a reliable denial of service of a shared component. Blocks the release. |
| medium | Needs an unusual precondition (a misconfiguration, a privileged insider, a chained issue) or has a limited impact; defence in depth is missing. Fixed or scheduled with an owner and a target version. |
| low | Hardening gap with no known way to exploit it; minor information disclosure. Listed with an owner and a target version. |
| info | Observation or recommendation; no security impact on its own. |

## Findings

| ID | Area | Severity | Status | Owner | Target version | Regression test |
|---|---|---|---|---|---|---|
<!-- v100-B2 findings -->

B2 findings (a separate table, so the anchor comments above do not split it):

| ID | Area | Severity | Status | Owner | Target version | Regression test |
|---|---|---|---|---|---|---|
| B2-01 | SSO: an organisation's IdP could sign in a member whose account belongs to another organisation, and that session could switch to the other organisation and change the account's MFA or delete it; such sessions are now kept to their SSO organisation and refused on identity routes (`SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS`) | high | fixed | B2 | 1.0.0 | `tests/test_sso_foreign_session_scope.py` |
| B2-02 | Authentication: two concurrent refreshes with one refresh token could both rotate it, so the second child session escaped reuse detection; the losing rotation now counts as reuse | medium | fixed | B2 | 1.0.0 | `tests/test_refresh_rotation_race_pg.py`, `tests/test_refresh_rotation_reuse.py` |
| B2-03 | SAML: signature verification moved from in-house code to `signxml`; identity is read only from the verified subtree, and a signature outside the Response or the Assertion is refused instead of ignored (hardening, no bypass found in the 0.9.0 code) | low | fixed | B2 | 1.0.0 | `tests/test_saml_signature_wrapping.py` |
| B2-04 | Authentication: account lockout | medium | open | backend maintainers | 1.1.0 | — |
| B2-05 | MFA: owner reset for members of several organisations | medium | open | backend maintainers | 1.1.0 | — |
| B2-06 | SSO: just-in-time provisioning | medium | open | backend maintainers | 1.1.0 | — |
| B2-07 | Authentication: login responses (account enumeration) | low | open | backend maintainers | 1.1.0 | — |
| B2-08 | MFA: step-up token scope | low | open | backend maintainers | 1.1.0 | — |
| B2-09 | Account deletion | low | open | backend maintainers | 1.1.0 | — |
| B2-10 | Secrets: connector credential key rotation | low | open | backend maintainers | 1.1.0 | — |
| B2-11 | Secrets: Helm chart secret scope per workload | low | open | deploy maintainers | 1.1.0 | — |
| B2-12 | SAML: IdP certificate validity dates (pinned-key model, unchanged from 0.9.0) | info | open | backend maintainers | 1.1.0 | — |
| B2-13 | Team: an administrator of one organisation could set the global password of a member whose account belongs to another organisation, then sign in as that user in the other organisation (found in the B2 review of the package); `set-password` now answers `403 foreign_identity` unless the administrator's organisation is the account's home (`TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET`) | critical | fixed | B2 | 1.0.0 | `tests/test_team_foreign_identity_password.py` |
| B2-14 | Team: adding members whose account belongs to another organisation (consent) | medium | open | backend maintainers | 1.1.0 | — |
| B2-15 | Team: member deactivation scope (availability across organisations); only the home organisation of an account deactivates it | medium | fixed | backend maintainers | Unreleased | `tests/test_member_account_rules.py` |

<!-- v100-C1 findings -->

C1 findings (a separate table, so the anchor comments above do not split it):

| ID | Area | Severity | Status | Owner | Target version | Regression test |
|---|---|---|---|---|---|---|
| C1-01 | Egress: webhook test deliveries reached hosts the URL check missed (names resolving to internal addresses, other IP notations); now resolved, checked against every non-public form, pinned, no redirects | high | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_egress.py` |
| C1-02 | Authorization: agent and MCP document tools checked the organisation only, not the per-document policy | high | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_isolation.py` |
| C1-03 | Authorization: graph-expanded chunks joined the retrieval set after the citation filter | high | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_isolation.py` |
| C1-04 | Egress: the Teams reply URL from the inbound activity was not checked before the bot token was sent | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_egress.py` |
| C1-05 | Uploads: no expansion limit on ZIP-based files (DOCX) before they were inflated in the worker | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_uploads.py` |
| C1-06 | Uploads: connector-ingested files ignored the fail-closed malware-scan policy | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_uploads.py` |
| C1-07 | Prompt injection: graph extraction and evaluation judge prompts carried document text without the untrusted-context markers and rule | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_prompt_injection.py` |
| C1-08 | Agent tools: the input budget was measured on the redacted arguments | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_agent_tools.py` |
| C1-09 | Tenant isolation: invitation acceptance and the browser OAuth callback wrote strict tables with no tenant bound (fails closed under `strict`) | medium | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_isolation_pg.py` |
| C1-10 | Tenant isolation: the ORM guard did not check deletes | low | fixed | C1 | 1.0.0 | `tests/test_security_review_c1_isolation.py` |
| C1-11 | Shared answer pages | low | open | backend maintainers | 1.1.0 | — |
| C1-12 | Chat share links | low | open | backend maintainers | 1.1.0 | — |
| C1-13 | Document parsing limits | low | open | backend maintainers | 1.1.0 | — |
| C1-14 | Profile avatars (object storage URLs) | low | open | backend maintainers | 1.1.0 | — |
| C1-15 | Organisation-configured external MCP servers | info | open | backend maintainers | 1.1.0 | — |
| C1-16 | Agent approval queue | info | open | backend maintainers | 1.1.0 | — |

<!-- coverage-round-1 findings -->

Coverage round 1 findings (found by the round-1 coverage tests after the B2 and C1 reviews; a
separate table, so the anchor comments above do not split it):

| ID | Area | Severity | Status | Owner | Target version | Regression test |
|---|---|---|---|---|---|---|
| CR1-01 | Authorization: `PATCH /organization` (organisation name and slug) checked authentication only, so any member, including a viewer, could rename the organisation; it now needs the owner or admin role | high | fixed | backend maintainers | Unreleased (after 1.0.0) | `tests/test_org_settings_cov.py` |
| CR1-02 | Authorization: `PATCH /organization/settings` (the analytics switch) checked authentication only; it now needs the owner or admin role | medium | fixed | backend maintainers | Unreleased (after 1.0.0) | `tests/test_org_settings_cov.py` |
| CR1-03 | Tenant isolation: document metadata writes (`PUT /documents/{document_id}/metadata`, `POST /admin/metadata/bulk-set`) did not check that the document belongs to the caller's organisation, so rows could be written against unknown or foreign document ids; such documents now get the safe `404` (bulk: skipped, nothing written) | medium | fixed | backend maintainers | Unreleased (after 1.0.0) | `tests/test_admin_metadata_http_cov.py` |
| CR1-04 | Tenant isolation: the evaluation-run troubleshooting bundle looked the run up by id only, so an administrator who knew another organisation's run id could export its summary; the lookup is now scoped through the run's evaluation set | high | fixed | backend maintainers | Unreleased (after 1.0.0) | `tests/test_troubleshooting_bundle_service_cov.py` |

## Authentication, MFA, SSO and SCIM (B2)

**Scope.** Password hashing parameters, login enumeration and timing, refresh rotation and
reuse detection, cookie flags and the CSRF origin check, session revocation (password reset,
MFA changes, deprovisioning), account lockout and rate limits; MFA code reuse window,
single-use recovery codes, step-up token scope and single use, the owner reset path; SAML
signature verification (replaced with `signxml` in this package), RelayState, certificate
rotation, the organisation binding of SSO sessions; SCIM token tenant binding and
deprovisioning.

**Files read.** `app/interfaces/http/{auth,auth_account,auth_cookies,auth_common,auth_mfa,auth_sso,team,team_mfa,admin_sso,admin_scim,scim,scim_common,profile,security_settings,security_sessions}.py`,
`app/auth/{passwords,session_repository,principal_snapshot,mfa_policy_check,step_up,dependencies}.py`,
`app/auth/providers/app_provider.py`,
`app/domains/auth/services/{lockout,totp,mfa_service,mfa_reset,mfa_challenge,one_time_tokens,session_issuer,account_recovery_service}.py`,
`app/domains/auth/repositories/mfa.py`,
`app/domains/sso/services/{saml_io,saml_signature,saml_validation,saml_state,sso_service}.py`,
`app/domains/scim/services/scim_service.py`, `app/core/settings/{auth,account_security}.py`.

**Suites run.** `pytest tests/test_saml_signature_wrapping.py`: 39 passed (18 wrapping and
algorithm vectors on the validator, 9 over HTTP with the generic answer and the audit reason,
entity expansion, NameID comment, and the checks that `signxml` does the verification and that
identity comes from its verified subtree). `pytest -k "saml or sso or scim or mfa or
billing_webhook or auth"`: 833 passed, 90 skipped (PostgreSQL-only tests). `pytest -m
"isolation or guardrails"`: 151 passed, 32 skipped. Full suite with coverage (SQLite):
7849 passed, 542 skipped, coverage 84.07% (ratchet 83.8%). `make test-postgres`: 492 passed,
15 skipped, including `tests/test_refresh_rotation_race_pg.py`, which answers `[200, 200]`
without the B2-02 fix and `[200, 403]` with it. `make audit`: no advisory for `signxml` or its
dependencies (the only report is the known dev-only `virtualenv`, see the CHANGELOG DEPS note).

**Result.** Passwords use Argon2id (64 MiB, 3 passes, configurable); unknown and password-less
accounts run a dummy hash before answering the same `401`. Refresh tokens are stored as hashes
and rotated by a conditional update; a rotated token used again revokes every session of the
user, and since B2-02 so does a refresh that loses a concurrent rotation. Refresh and
session-hint cookies are `HttpOnly`, `Secure` and `SameSite` from settings; with
`SameSite=None` the cookie routes check `Origin` against `CORS_ORIGINS`. Password reset, MFA
reset and enrolment, SCIM deactivation and account deletion revoke sessions, and access
tokens are checked against the session row on every request (principal cache of 30 seconds,
dropped on revocation). TOTP codes are checked over the whole window in constant time and a
used step is refused (conditional update); recovery codes and step-up tokens are single use
(conditional updates) and step-up tokens are bound to the user and session. SAML: `signxml`
verifies with the configured certificates only and identity is read from the verified subtree
(B2-03); RelayState is reduced to a relative path; several certificates may be configured
during a rotation. SCIM tokens are stored as SHA-256 hashes, resolve to one organisation, and
bind it as the tenant before any write; SCIM acts only on users of that organisation. Team
administration: since B2-13, `POST /team/members/{id}/set-password` changes the password only
when the administrator's organisation is the account's home (`app/auth/foreign_identity.py`;
`tests/test_team_foreign_identity_password.py` on SQLite and PostgreSQL: the refusal, the
audit row `team.member.password_set.refused`, the metric
`rudix_team_foreign_identity_refusals_total`, the home organisation path, and the off switch).
Fixed: B2-13 (critical), B2-01 (high), B2-02, B2-03, B2-15. Open: B2-04, B2-05, B2-06, B2-14
(medium), B2-07, B2-08, B2-09 (low), B2-12 (info).

## Payments webhooks (B2)

**Scope.** Signature and timestamp tolerance, constant-time comparison, body limits, dedupe,
out-of-order events, tenant resolution from metadata, and logging.

**Files read.** `app/interfaces/http/billing_webhooks.py`,
`app/domains/billing/providers/{base,factory,none_provider}.py`,
`app/domains/billing/providers/stripe/{adapter,webhook_signature,client}.py`,
`app/domains/billing/services/billing_events.py`.

**Suites run.** Inside `pytest -k "... billing_webhook ..."` above, and the billing tests in
the full suite.

**Result.** The raw body (at most 1 MiB) is verified before it is parsed; `Stripe-Signature`
is parsed strictly (ASCII digits and hex only, at most 16 signatures), every `v1` is compared
in constant time against the current and the previous secret, the timestamp is checked only
after a valid signature and within `BILLING_WEBHOOK_TOLERANCE_SECONDS` in either direction.
Event rows are unique per provider and event id and locked on PostgreSQL, so a duplicate is a
no-op and a concurrent retry of a failed event waits; events older than the stored state are
ignored (`stale_event`). The organisation comes from the stored customer mapping first;
metadata only binds a customer that has none, and a mismatch is refused. Logs carry the event
id, type and result only. No finding.

## Secrets handling (B2)

**Scope.** The settings snapshot, log redaction, `CredentialCipher` key handling and
rotation, API key and service-account token hashing, the Helm chart secret scope (read only),
and the troubleshooting bundle redaction.

**Files read.** `app/core/settings/snapshot.py`, `app/core/logging.py`,
`app/core/tracing_redaction.py`, `app/domains/connectors/services/credential_crypto.py`,
`app/domains/auth/services/mfa_secrets.py`,
`app/domains/api_keys/services/api_keys_service.py`,
`app/domains/service_accounts/services/service_accounts_service.py`,
`app/domains/admin/services/troubleshooting_bundle_service.py`,
`app/domains/admin/schemas/troubleshooting_bundle.py`,
`deploy/helm/rudix/values.yaml` and the deployment templates (read only).

**Suites run.** `tests/test_settings_split.py` (snapshot fixture, field list), the tracing
redaction, API key, service-account and connector credential tests in the full suite.

**Result.** The settings snapshot reports secrets only as `*_set` booleans; the new B2 field is
a boolean. Structured logs mask sensitive keys, `key=value` pairs, bearer tokens and
authorization headers, and the uvicorn access log masks credential query values. API keys,
service-account tokens, SCIM tokens and refresh tokens are random values stored as SHA-256
hashes; MFA secrets are encrypted with a key id and fail closed (`503 mfa_unavailable`).
Connector credentials are encrypted with Fernet and fingerprinted with a derived HMAC key;
outside development and test a dedicated key is required. The chart never creates a Secret
with values and the frontend never receives the backend Secret. Troubleshooting bundles
redact prompts, snippets, PII and source content by default (an admin may turn parts off per
export) and always replace stored error messages with a placeholder. Open: B2-10, B2-11 (low).

## Tenant isolation and strict RLS (C1)

**Scope.** Strict RLS and the ORM guard; table classification (strict, lookup, identity,
pending); tenant binding of unauthenticated, worker, WebSocket, and pipeline paths; cache
keys of security-sensitive values; the organisation filter on every Qdrant search, delete,
count, and reuse path and on keyword search; citation validation; per-document policy on
every retrieval surface (chat, graph, agent tools, MCP); shared chat and answer pages.

**Files read.** `app/db/rls.py`, `app/db/tenant_context.py`, `app/db/session.py`,
`app/core/cache.py`, `app/application/chat/pipeline/config_cache.py`,
`app/auth/providers/app_provider.py` (principal snapshot), `app/application/chat/pipeline/stages/{authorize,retrieve}.py`,
`app/application/chat/citation_access.py`, `app/application/chat/scope_inventory.py`,
`app/application/chat/pipeline/controls.py`, `app/domains/chat/services/{query_retrieval_service,keyword_retrieval_service,keyword_search_query,source_scope_service,graph_retrieval_service,citation_service}.py`,
`app/domains/documents/services/{qdrant_service,qdrant_filters}.py`,
`app/domains/agents/services/document_intelligence_tools.py`,
`app/interfaces/http/{team_invitations,connectors,chat_shares,chat_answer_shares}.py`,
`app/domains/connectors/services/oauth_lifecycle.py`, `app/workers/base_task.py`,
`tests/test_rls_coverage.py`, `tests/test_rls_enforcement_pg.py`,
`tests/test_rls_resolved_tenant_pg.py`, `tests/test_rag_isolation_f144.py`.

**Suites run.** `RLS_ENFORCEMENT=strict pytest -m "isolation or guardrails"` on SQLite:
112 passed, 28 skipped before the fixes; 147 passed, 32 skipped after (the skips are the
PostgreSQL-only tests of those markers). `pytest tests/test_rls_coverage.py
tests/test_qdrant_org_filter_paths.py`: 32 passed. `make test-postgres` (with
`TEST_MIGRATIONS_DATABASE_URL`; the RLS suites run as the non-owner probe role under
`strict`): 471 passed, 8 skipped, including the four new probe-role tests in
`tests/test_security_review_c1_isolation_pg.py`.

**Result.** Every table with `organization_id` is in exactly one list
(`test_every_organization_table_is_in_exactly_one_list`); the three identity tables keep RLS
off by design (one user spans organisations) and are read through user-scoped queries; the
lookup tables keep the legacy condition for pre-authentication lookups; `document_chunks`
stays pending until the operator backfill step. Cache values are keyed by organisation (AI
policy, RAG and model profiles, answer template, verified answers, query embeddings) or by
user and session (principal snapshot). Every Qdrant path builds its filter with
`build_organization_filter`, and the retrieval results are checked again per point; the new
`tests/test_qdrant_org_filter_paths.py` inspects the filter for each scope shape (`all`,
explicit documents, collections or uploaded sets, empty scopes that never reach Qdrant) and
the keyword SQL for both tenant plans. Citations only accept chunk ids from the retrieved
set (`CitationService.build_citations`). Shared chat and answer pages require an
authenticated member of the same organisation. Fixed: C1-02, C1-03, C1-09, C1-10. Open:
C1-11, C1-12 (low).

## Upload handling (C1)

**Scope.** Upload route and workflow, extension, MIME, magic bytes, size and empty checks,
encrypted PDFs, malware scan policy, duplicate detection, DLP, ZIP-based formats, parser
limits, storage keys and `Content-Disposition`, private object storage and downloads, and the
connector ingestion bridge.

**Files read.** `app/interfaces/http/documents.py` (upload and download),
`app/application/documents/workflows.py`, `app/domains/documents/services/{upload_validation,malware_scan,duplicate_detection,text_extraction}.py`,
`app/workers/ingestion/stages/dlp.py`, `app/domains/connectors/services/ingestion_bridge.py`,
`app/domains/connectors/services/sync/writer.py`, `app/interfaces/http/profile.py` (avatars),
`app/clients/object_storage.py`.

**Suites run.** `pytest -k "upload or ingestion_bridge or extraction or malware or docx"`:
328 passed, 2 skipped (before the new tests); `tests/test_security_review_c1_uploads.py`:
17 passed.

**Result.** Storage keys are UUIDs (`uploads/{org}/{user}/{document}.{ext}`,
`connectors/{org}/{uuid}.{ext}`), never the filename; filenames reject path separators and
NUL; `Content-Disposition` uses RFC 5987 percent-encoding; documents are downloaded through
the API after the document policy check, never from a public object URL. Fixed: C1-05
(DOCX expansion limits on upload, connector ingestion, and before extraction) and C1-06
(connector files follow the fail-closed scan policy). Open: C1-13, C1-14 (low).

## Prompt-injection defences (C1)

**Scope.** The question guard, retrieved-text delimiting and the instruction hierarchy in
every LLM call that carries document text, organisation-editable templates, tool outputs,
graph evidence, citation validation and the verifier, rich answer rendering, shared answer
pages, and bot replies.

**Files read.** `app/core/safety_guardrails.py`, `app/domains/chat/services/{untrusted_context,prompt_service,context_injection_scan,rerank_service,conflict_detection_service,grounded_answer_verifier,answer_refiner_service,query_rewriting_service}.py`,
`app/domains/graph/services/{entity_extraction_service,relation_extraction_service}.py`,
`app/workers/evaluation/judge.py`, `app/domains/agents/services/runtime_start.py`,
`app/application/chat/pipeline/stages/{guard,_packing}.py`, and the frontend
`src/components/chat/rich-answer/`.

**Suites run.** `pytest -m guardrails` (inside the 147 above);
`tests/test_security_review_c1_prompt_injection.py`: 4 passed. Frontend:
`npx vitest run src/components/chat/rich-answer/RichAnswer.security.test.tsx
src/components/chat/SharedAnswerPage.test.tsx src/components/admin/bots/BotPanels.test.tsx`:
3 files, 64 tests passed.

**Result.** The untrusted-context rule is added in code, so an organisation template cannot
drop it; the question guard runs before retrieval and in agent runs; selected chunks are
scanned and down-ranked by default; citations must name retrieved chunk ids. Agent tool
outputs reach callers as data and are not fed back into an LLM planner. Fixed: C1-07 (graph
entity and relation extraction and the evaluation judge now use the markers and the rule).

## MCP and agent tool policies (C1)

**Scope.** `ToolSpec` effect policy, required roles, surfaces, budgets and redaction;
idempotency for side-effect tools; MCP exposure; the MCP adapter's use of the executor;
organisation MCP policy; approval queue authorisation; trace share tokens.

**Files read.** `app/domains/agents/schemas/agent_tools.py`,
`app/domains/agents/services/{tool_registry,tool_executor,document_intelligence_tools,trace_service}.py`,
`app/domains/agents/services/external_mcp/{http_client,manager}.py`,
`app/domains/admin/services/governance_service.py`, `app/mcp/{server,resource_runtime,tool_catalog,policy}.py`,
`app/interfaces/http/agent_runs.py` (approval decisions).

**Suites run.** `pytest -k "agent or mcp"`: 269 passed, 7 skipped;
`tests/test_security_review_c1_agent_tools.py`: 7 passed; the combined
`pytest -k "security_review_c1 or ssrf or upload or prompt_injection or mcp or agent_tool"`:
318 passed, 6 skipped.

**Result.** Side-effect tools require an idempotency key and are API-only; MCP lists and
runs read-only tools with the MCP surface only, through the same executor (role,
organisation, budget, redaction, approval). Approval decisions are owner/admin only and
scoped to the organisation and run; trace share tokens are stored as SHA-256 hashes. Fixed:
C1-02 (document policy in the document tools, which the MCP tools and resources call) and
C1-08 (input budget on raw arguments). Open: C1-15, C1-16 (info).

**Review follow-up (C1-02).** The first fix checked the documents named in `document_ids`
only. Without `document_ids` (`answer_from_context`, and so the MCP `documents.citations`
resource without a document) retrieval spans the organisation, and its chunks now pass the
`cite` policy before the prompt (`filter_chunks_by_document_access`). `search_documents`
returns `has_more` from the unfiltered page and the MCP list and search resources page on
it, so a page of hidden rows no longer ends paging for members. Regression tests in
`tests/test_security_review_c1_isolation.py`.

## Webhook and connector egress (C1)

**Scope.** Every outbound HTTP client: webhook deliveries, bot replies (Slack, Teams),
connector providers and OAuth token endpoints, SAML metadata, external MCP servers, model
providers (OpenAI-compatible and local), Langfuse, the OTLP exporter and `traceparent`
propagation, email providers, billing, and avatars.

**Files read.** `app/domains/webhooks/schemas/webhooks.py`, `app/interfaces/http/admin_webhooks.py`,
`app/domains/bots/services/delivery.py`, `app/domains/connectors/providers/*/adapter.py`,
`app/domains/connectors/services/oauth_http_client.py`, `app/domains/sso/services/saml_io.py`,
`app/domains/agents/services/external_mcp/http_client.py`, `app/core/tracing_propagation.py`,
`app/core/settings/{ai_providers,observability,tracing,auth}.py`,
`app/domains/email/providers/*.py`, `app/interfaces/http/profile.py`.

**Suites run.** `tests/test_security_review_c1_egress.py`: 71 passed (every non-public
address form, syntax, resolution, pinning, the webhook API, Teams replies);
`tests/test_bots_api.py`, `tests/test_admin_webhooks_api.py`,
`tests/test_connection_release_r0401.py`: 34 passed.

**Result.** URLs that an admin or a user controls now go through `app/core/egress_guard.py`
(webhook test deliveries, Teams replies); SAML metadata already had an equivalent guard
(`saml_io.py`). Connector API hosts and OAuth token endpoints come from the provider
registry; model provider, Langfuse, OTLP, email, and external MCP server URLs are operator
configuration (settings), not tenant input; `traceparent` goes only to first-party hosts
since 0.9.0, and pinned requests carry an address host, so they get none. Avatars are
uploaded, never fetched. Fixed: C1-01 (high) and C1-04.

## Coverage round 1 follow-up

**Scope.** The four security defects among the seventeen that the round-1 coverage tests
recorded as strict expected failures: role checks on organisation writes, organisation
scoping of document metadata writes and of the troubleshooting bundle.

**Files read.** `app/interfaces/http/org_settings.py`, `app/auth/dependencies.py`
(`require_roles`, `require_document_access`), `app/interfaces/http/admin_metadata.py`,
`app/domains/metadata/services/metadata_service.py`,
`app/domains/admin/services/troubleshooting_bundle_service.py`,
`app/domains/evaluations/repositories/evaluations.py`,
`frontend/src/components/settings/OrganizationSettingsTab.tsx` and its sections.

**Result.** Organisation profile and settings writes use the same `require_roles(owner,
admin)` dependency as the admin settings routes (standard `403`; the settings UI already
showed the forms to owners and admins only). Metadata writes look the document up with the
caller's organisation, as `require_document_access` does, before any row is written; unknown
and foreign documents get the same `404`. The evaluation-run bundle joins the evaluation set
and filters on its organisation, as `get_evaluation_run_for_organization` does; a foreign run
raises the same not-found as an unknown id. Severity: CR1-04 is rated high rather than
critical because it needs an administrator and a random run id that is never shown to other
organisations. Fixed: CR1-01 to CR1-04.

## External penetration test (operator)

Not yet reviewed. An external penetration test is an operator step outside the repository;
its report is not committed here, and only the findings summary (in the format above) is.

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
- 2026-11-28: C1 sections and findings C1-01 to C1-16 (`1.0.0`, C1, R10-04).
- 2026-11-28: C1 review follow-up on C1-02 (organisation-wide grounded tool calls,
  `search_documents.has_more`).
- 2026-11-28: B2 sections and findings B2-01 to B2-12; SAML signature verification with
  `signxml` 5.3.0 (`1.0.0`, B2, R10-04).
- 2026-11-28: B2 package review: findings B2-13 (critical, fixed) and B2-14, B2-15 (medium,
  open) in team administration.
- 2026-11-29: coverage round 1 follow-up: findings CR1-01 to CR1-04 (fixed).
