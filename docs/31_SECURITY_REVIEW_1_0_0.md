# Security Review 1.0.0

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Draft (`1.0.0`, R10-04). C1's five areas are reviewed (findings C1-01 to C1-16).
  B2's three areas (authentication, MFA, SSO and SCIM; payment webhooks; secrets) are not
  reviewed on `develop`: B2 is not merged. The external penetration test is an operator step.
- `Last Updated`: 2026-11-28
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

Not yet reviewed.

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

## Authentication, MFA, SSO and SCIM (B2)

Not yet reviewed.

## Payments webhooks (B2)

Not yet reviewed.

## Secrets handling (B2)

Not yet reviewed.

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

## External penetration test (operator)

Not yet reviewed. An external penetration test is an operator step outside the repository;
its report is not committed here, and only the findings summary (in the format above) is.

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
- 2026-11-28: C1 sections and findings C1-01 to C1-16 (`1.0.0`, C1, R10-04).
- 2026-11-28: C1 review follow-up on C1-02 (organisation-wide grounded tool calls,
  `search_documents.has_more`).
- 2026-11-28: release integrator: Status line updated (C1 reviewed; B2 not merged, its
  sections not reviewed on `develop`).
