# Post-1.0 Roadmap — Overview (`1.1.0` to `1.6.0`)

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned (nothing in this roadmap is implemented)
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93` (`1.0.0` version strings, not tagged)
- `Related Docs`: [01_EXECUTION_PLAN.md](./01_EXECUTION_PLAN.md),
  [V1_1_0_IMPLEMENTATION_PLAN.md](./V1_1_0_IMPLEMENTATION_PLAN.md),
  [V1_2_0_IMPLEMENTATION_PLAN.md](./V1_2_0_IMPLEMENTATION_PLAN.md),
  [V1_3_0_IMPLEMENTATION_PLAN.md](./V1_3_0_IMPLEMENTATION_PLAN.md),
  [V1_4_0_IMPLEMENTATION_PLAN.md](./V1_4_0_IMPLEMENTATION_PLAN.md),
  [V1_5_0_IMPLEMENTATION_PLAN.md](./V1_5_0_IMPLEMENTATION_PLAN.md),
  [V1_6_0_IMPLEMENTATION_PLAN.md](./V1_6_0_IMPLEMENTATION_PLAN.md)

## 1. Purpose

Six releases after `1.0.0`. Each has its own implementation plan with work packages, files,
schema, API contracts, tests, rollout, and exit criteria. This file holds what is shared:
the release map, the order, the rules every package follows, and the decisions the owner
still has to take.

## 2. Release map

| Version | Theme | Plan | Depends on |
|---|---|---|---|
| `1.1.0` | Organization-owned model keys (OpenAI, Anthropic, Gemini), owner-only, per-org tracing | [V1_1_0](./V1_1_0_IMPLEMENTATION_PLAN.md) | — |
| `1.2.0` | Token efficiency and answer accuracy for chat | [V1_2_0](./V1_2_0_IMPLEMENTATION_PLAN.md) | `1.1.0` provider protocol (R11-04) for provider prompt caching |
| `1.3.0` | Agentic tool calling with guardrails, audit, observability, evaluation | [V1_3_0](./V1_3_0_IMPLEMENTATION_PLAN.md) | `1.1.0` (messages and tools in the protocol), `1.2.0` (caches, utility profile, eval on the real pipeline) |
| `1.4.0` | Document relationship graph in Neo4j | [V1_4_0](./V1_4_0_IMPLEMENTATION_PLAN.md) | — (the agent tool in R14-09 needs `1.3.0`) |
| `1.5.0` | Rust document-processing service | [V1_5_0](./V1_5_0_IMPLEMENTATION_PLAN.md) | A recorded ingestion baseline (R15-01) |
| `1.6.0` | UI/UX redesign: navigation, admin clarity | [V1_6_0](./V1_6_0_IMPLEMENTATION_PLAN.md) | The owner's design |

Recommended order: `1.1.0`, then `1.2.0` (its measurement package R12-01 can start alongside
`1.1.0`), then `1.3.0`, `1.4.0`, `1.5.0`. `1.6.0` starts when the design arrives; its
preparation package (R16-01) can run at any time.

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
| Graph | No document-to-document edges; name lookup is a label scan | `backend/app/domains/graph/schema.py` |
| Graph permissions | Traversal is filtered by org only; evidence by document | `backend/app/domains/graph/repositories/graphrag_repository.py` |
| Ingestion CPU | OCR sequential per page; CPU work inside the async loop | `backend/app/domains/documents/services/ocr_service.py` |
| Non-Python services | None | — |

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
| `DocumentRelation` edge model and `GraphRelationService` | R14-02 | R13 tool `get_related_documents` (R14-09) |

## 7. Out of scope

- Billing changes for organizations that use their own keys (usage is still recorded).
- Fine-tuning, model hosting, or a model marketplace.
- Replacing Qdrant, Postgres, RabbitMQ, or Redis.
- Moving the API or the Celery workers to Rust.
