# Post-1.0 Roadmap - Overview (`1.1.0` to `1.9.0`)

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned (nothing in this roadmap is implemented)
- `Last Updated`: 2026-12-15
- `Baseline`: `develop` at `852dcb93` (`1.0.0` version strings, not tagged)
- `Related Docs`: [01_EXECUTION_PLAN.md](./01_EXECUTION_PLAN.md),
  [V1_1_0_IMPLEMENTATION_PLAN.md](./V1_1_0_IMPLEMENTATION_PLAN.md),
  [V1_2_0_IMPLEMENTATION_PLAN.md](./V1_2_0_IMPLEMENTATION_PLAN.md),
  [V1_3_0_IMPLEMENTATION_PLAN.md](./V1_3_0_IMPLEMENTATION_PLAN.md),
  [V1_4_0_IMPLEMENTATION_PLAN.md](./V1_4_0_IMPLEMENTATION_PLAN.md),
  [V1_5_0_IMPLEMENTATION_PLAN.md](./V1_5_0_IMPLEMENTATION_PLAN.md),
  [V1_6_0_IMPLEMENTATION_PLAN.md](./V1_6_0_IMPLEMENTATION_PLAN.md),
  [V1_7_0_IMPLEMENTATION_PLAN.md](./V1_7_0_IMPLEMENTATION_PLAN.md),
  [V1_8_0_IMPLEMENTATION_PLAN.md](./V1_8_0_IMPLEMENTATION_PLAN.md),
  [V1_9_0_IMPLEMENTATION_PLAN.md](./V1_9_0_IMPLEMENTATION_PLAN.md)

## 1. Purpose

Nine releases after `1.0.0`. Each has its own implementation plan with work packages, files,
schema, API contracts, tests, rollout, and exit criteria. This file holds what is shared:
the release map, the order, the rules every package follows, and the decisions the owner
still has to take.

## 2. Release map

| Version | Theme | Plan | Depends on |
|---|---|---|---|
| `1.1.0` | Organization-owned model keys (OpenAI, Anthropic, Gemini), owner-only, per-org tracing | [V1_1_0](./V1_1_0_IMPLEMENTATION_PLAN.md) | - |
| `1.2.0` | Token efficiency and answer accuracy for chat | [V1_2_0](./V1_2_0_IMPLEMENTATION_PLAN.md) | `1.1.0` provider protocol (R11-04) for provider prompt caching |
| `1.3.0` | Agentic tool calling with guardrails, audit, observability, evaluation | [V1_3_0](./V1_3_0_IMPLEMENTATION_PLAN.md) | `1.1.0` (messages and tools in the protocol), `1.2.0` (caches, utility profile, eval on the real pipeline) |
| `1.4.0` | Document relationship graph in Neo4j | [V1_4_0](./V1_4_0_IMPLEMENTATION_PLAN.md) | - (the agent tool in R14-09 needs `1.3.0`) |
| `1.5.0` | Rust document-processing service | [V1_5_0](./V1_5_0_IMPLEMENTATION_PLAN.md) | A recorded ingestion baseline (R15-01) |
| `1.6.0` | UI/UX redesign: navigation, admin clarity | [V1_6_0](./V1_6_0_IMPLEMENTATION_PLAN.md) | The owner's design |
| `1.7.0` | Full organization export and import between instances, with archive backward compatibility | [V1_7_0](./V1_7_0_IMPLEMENTATION_PLAN.md) | - (covers whatever tables exist when it ships) |
| `1.8.0` | Evaluation runs: resumable execution, pinned datasets, trustworthy metrics, judge calibration, comparison with significance | [V1_8_0](./V1_8_0_IMPLEMENTATION_PLAN.md) | - (R12-11 and R13-08 plug into its executor interface) |
| `1.9.0` | AI Protect: detection of risky assistant and agent activity, security issues with threat timelines, agent insights, sensitive content protection, checks before content leaves Rudix | [V1_9_0](./V1_9_0_IMPLEMENTATION_PLAN.md) | `1.3.0` (tool calls, approvals), `1.2.0` utility profile (R12-02); navigation from `1.6.0`; registry from `1.7.0` when merged |

Recommended order: `1.1.0`, then `1.2.0` (its measurement package R12-01 can start alongside
`1.1.0`), then `1.3.0`, `1.4.0`, `1.5.0`. `1.6.0` starts when the design arrives; its
preparation package (R16-01) can run at any time. `1.7.0` has no dependency and can be moved
earlier; once its registry (R17-01) is merged, every later package that adds a table or
column must classify it there. `1.8.0` also has no dependency; its reliability packages (R18-01 to
R18-04) are recommended before `1.2.0` starts measuring (decision D17), because R12-01, the
`1.2.0` gates, and every later release's measurements read evaluation runs.

`1.9.0` comes after `1.3.0` is in production use, because it watches agent activity. Its
detection packages run in record-only mode first (D24).

### Proposed after `1.9.0` (no plan yet)

These came from a product comparison and are not scheduled. Each needs its own plan before
work starts.

- Model routing by task type and complexity across the configured providers, chosen from
  evaluation results, with the answering model shown to the user.
- Connectors for Slack, GitHub, Jira, Microsoft Teams, and Salesforce, after source permissions
  are enforced: `CONNECTOR_EXPANSION_PLAN.md` (proposed).
- People and systems in the graph (from SCIM and document authors), with a People page and
  "who knows about X".
- Opt-in personal memory and ranking from each user's feedback.
- A home screen with one entry for ask, search, and create, scheduled recurring chats, and
  voice input (with the `1.6.0` design).
- Agent and bot templates per department (Sales, Support, Engineering, HR, Marketing,
  Finance, Legal, IT).
- Value analytics: estimated time saved, computed from minutes-per-task figures the admin
  sets, always labelled as an estimate.
- People and calendar context for third-party agents through the existing MCP server and SDK.

## 3. What the code looks like today (verified on the baseline)

| Area | Fact | Where |
|---|---|---|
| Provider keys | Global env `SecretStr` only; no per-org key storage | `backend/app/core/settings/ai_providers.py` |
| Providers | `openai` and `local` (OpenAI-compatible) adapters only | `backend/app/domains/ai/providers/factory.py` |
| Org provider settings (F152) | Stored and shown, never read by the runtime | `backend/app/models/model_provider_settings.py` |
| Governance (F225) | `check_provider_governance` is called only from tests | `backend/app/domains/ai/profile/service.py` |
| Langfuse (F271) | One global client; only chat queries traced | `backend/app/core/langfuse_tracer.py` |
| Chat LLM calls | Default question: about 3 rerank calls plus 1 generation | `backend/app/domains/chat/services/rerank_service.py` |
| Auxiliary stages | All use the chat profile's model | `backend/app/domains/chat/services/aux_llm.py` |
| Prompt caching | Defeated by a random boundary at the prompt start | `backend/app/domains/chat/services/prompt_service.py` |
| Chat history | Not sent to the model | `backend/app/application/chat/pipeline/pipeline.py` |
| Agent runtime | Fixed keyword plan; no model tool calling | `backend/app/domains/agents/services/runtime_plan.py` |
| Agent usage | Only the last step's tokens recorded; rerank uncounted | `backend/app/domains/agents/services/runtime_outcome.py` |
| Evaluation | Reimplements retrieve, rerank, generate; not `ChatPipeline` | `backend/app/workers/evaluation/question.py` |
| Evaluation run | One task with a 1500 s limit; a retry deletes all results and restarts; no dataset version pinned; failed questions left out of averages | `backend/app/workers/evaluation/run.py`, `target.py` |
| Graph | No document-to-document edges; name lookup is a label scan | `backend/app/domains/graph/schema.py` |
| Graph permissions | Traversal is filtered by org only; evidence by document | `backend/app/domains/graph/repositories/graphrag_repository.py` |
| Ingestion CPU | OCR sequential per page; CPU work inside the async loop | `backend/app/domains/documents/services/ocr_service.py` |
| Non-Python services | None | - |
| Export and import (F186) | Metadata-only JSON built in the request; no files, chunks, vectors, or graph; import creates three record types | `backend/app/domains/admin/services/portability_service.py` |

## 4. Rules for every package

These repeat [AGENTS.md](../../AGENTS.md) where a rule decides the shape of the work.

- Additive first: new tables, columns, settings, and endpoints; existing payloads keep their
  fields. A removed or renamed behaviour keeps a compatibility alias for one release.
- Every new behaviour sits behind a setting that defaults to the current behaviour, and where
  it is per organization, behind a feature flag in the F159 precedence (env, then org).
- Schema changes ship an Alembic migration with a downgrade, RLS registration for tenant
  tables, and a data-safety note in the plan.
- Tenant isolation is tested, not assumed: each package that touches org data adds a
  cross-organization test (marker `isolation`).
- No secret, prompt, document text, or token in logs, traces, audit metadata, or API errors.
- Backend 100% and frontend 100% coverage gates stay; check coverage before each push.
- No figure (latency, tokens, cost, accuracy) is written into a doc unless it was measured;
  targets are stated as targets.
- New production dependencies and services need the owner's approval (section 5).
- From R17-01 on, a new table or column is classified in the portability registry, and a
  migration that changes an exported table ships an archive upcaster or a no-change marker.

## 5. Decisions the owner has to take

The plans assume the recommended option. Each plan lists the fallback.

| # | Decision | Recommended | Needed before |
|---|---|---|---|
| D1 | Add `anthropic` and `google-genai` SDKs to `backend/pyproject.toml` | Yes | R11-05, R11-06 |
| D2 | Organization with no key of its own | Use the platform key when `PLATFORM_KEY_FALLBACK_ENABLED=true` (default true for existing orgs); owners can set "own keys only" | R11-07 |
| D3 | Langfuse per organization | Shared project tagged by organization, plus optional owner-provided Langfuse keys | R11-10 |
| D4 | Master-key management for stored credentials | Env key ring with rotation (MultiFernet); KMS envelope as a later option | R11-01 |
| D5 | Reranker | Dedicated reranker behind a `RerankProvider` protocol: hosted rerank API first, self-hosted cross-encoder optional | R12-03 |
| D6 | Answer cache | Exact-match cache on by default; semantic cache off by default | R12-08 |
| D7 | Rust scope | One `rudix-docproc` service; OCR and PDF first, chunking after parity | R15-02 |
| D8 | Rust transport | HTTP/JSON with object-storage references (no new protocol tooling) | R15-02 |
| D9 | Neo4j edition | Stay on Community; uniqueness enforced by `MERGE` plus tests | R14-01 |
| D10 | Import target | Always a new organization; no merge into an existing one | R17-07 |
| D11 | Who can import | Instance operator through a CLI; owner API off by default | R17-09 |
| D12 | Secrets in an archive | Never exported; re-issued or re-entered on the target | R17-01 |
| D13 | Passwords and MFA | Not exported; users set a password by email and re-enrol MFA | R17-08 |
| D14 | Vectors | Exported and reused when the embedding model matches, otherwise re-embedded | R17-05 |
| D15 | Archive encryption | Required, passphrase-derived key, existing AES-256-GCM stream format | R17-02 |
| D16 | Billing records | Not exported; the target assigns a plan | R17-01 |
| D17 | When to build evaluation runs | Reliability packages (R18-01 to R18-04) before `1.2.0` | R12-01 |
| D18 | Judge model | Separate judge profile; flag when it equals the answer model | R18-06 |
| D19 | Human labels for the judge | Small labelled calibration set per organization | R18-06 |
| D20 | Statistics | Standard library bootstrap and paired tests; no new dependency | R18-05 |
| D21 | Chunk text in run results | Shown only to users who can open the document | R18-09 |
| D22 | In-app scheduled runs | Per dataset, off by default | R18-11 |
| D23 | How data is assigned to a customer, team, or project | Scope labels on collections and connector sources, optionally from a metadata field | R19-01 |
| D24 | Inline enforcement | `record` by default; `require_approval` and `block` only for side-effect tool calls and outbound deliveries | R19-07 |
| D25 | Topic detection method | Embedding similarity with confidence bands; utility model confirms the medium band | R19-05 |
| D26 | Prompt and answer text in an issue | Never copied; read live with `ai_security:view_content`, every view audited | R19-04 |
| D27 | Who is named in an issue | Pseudonymous in lists; name shown on opening, audited | R19-04 |
| D28 | Inline check failure | Fail closed for `block` on outbound deliveries, fail open with an event elsewhere | R19-07 |
| D29 | Retention | Activity events 90 days, issues and findings 1 year, configurable per organization | R19-02 |
| D30 | MCP exposure of AI Protect | None in `1.9.0` | R19-09 |
| D31 | Matched values in findings | Never stored; detector, count, confidence, location only | R19-06 |

## 6. Cross-release contracts

Later releases build on these; a package that changes one updates every plan that names it.

| Contract | Introduced | Used by |
|---|---|---|
| `ProviderContext` (organization, credential source, task type) passed to the provider factory | R11-07 | R12-02, R12-03, R13-01, R14-04 |
| `ChatCompletionRequest.messages`, `tools`, `cache_hints` | R11-04 | R12-05, R13-01 |
| `TaskType.utility` and `TaskType.rerank` profiles | R12-02, R12-03 | R13-03, R14-04 |
| `TokenLedger` entry shape with `cached_tokens` per stage | R12-01 | R13-07, R13-08 |
| `trace_llm_call` (one tracing entry point for every model call) | R11-10 | R12-01, R13-07, R14-04 |
| Evaluation through `ChatPipeline` | R12-11 | R13-08, R14-10 |
| `QuestionExecutor` protocol, run fingerprint, and run summary shape | R18-01, R18-03 | R12-01, R12-11, R13-08, R14-10 |
| `DocumentRelation` edge model and `GraphRelationService` | R14-02 | R13 tool `get_related_documents` (R14-09) |
| Portability registry (table and column classification) and archive `format_version` | R17-01, R17-02 | Every later package that changes the schema |
| `ai_activity_events` shape (content-free, one per action) | R19-02 | R19-03, R19-08, and any later feature that emits assistant or agent activity |
| `OutboundContentGuard` (one checkpoint before content leaves Rudix) | R19-07 | Every later exit point (new bot, connector write, share type) |
| Content detector framework (`content_detectors`) | R19-05 | R19-06, R19-07, AI response policies |

## 7. Out of scope

- Billing changes for organizations that use their own keys (usage is still recorded).
- Fine-tuning, model hosting, or a model marketplace.
- Replacing Qdrant, Postgres, RabbitMQ, or Redis.
- Moving the API or the Celery workers to Rust.
