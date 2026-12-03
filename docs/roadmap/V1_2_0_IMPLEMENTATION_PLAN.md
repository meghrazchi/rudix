# v1.2.0 — Token Efficiency and Answer Accuracy: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [V1_1_0_IMPLEMENTATION_PLAN.md](./V1_1_0_IMPLEMENTATION_PLAN.md),
  [../03_RAG_WORKFLOW.md](../03_RAG_WORKFLOW.md),
  [../12_EVALUATION_AND_MONITORING.md](../12_EVALUATION_AND_MONITORING.md)

## 1. Purpose

Lower the tokens and cost of a chat question without lowering accuracy, and raise accuracy
where the pipeline has known gaps. Every change is measured against a recorded baseline and
guarded by evaluation gates on both accuracy and cost.

## 2. Where tokens go today

From the code on the baseline (figures are derived from settings, not measured; R12-01
replaces them with measurements):

| # | Source | Detail |
|---|---|---|
| 1 | LLM rerank, on by default | 20 candidates, batch 8, 2000 chars each: about 3 calls on the chat model |
| 2 | Generation prompt | 5 chunks up to 512 tokens after parent expansion, 9 metadata lines per chunk, rules plus JSON schema, no `max_tokens` |
| 3 | Retries | A JSON parse failure or empty output resends the whole prompt |
| 4 | Optional stages | Rewrite, verifier, conflict detection, refiner, tree search: each a call on the chat model when enabled |
| 5 | Decomposition | Up to 4 sub-queries multiply embeddings and candidates |
| 6 | No provider prompt caching | A random boundary sits at the start of the prompt |
| 7 | Evaluation judge | One call per question per target |

## 3. Work packages

Merge order: R12-01 first. Then R12-02 to R12-07 in any order. R12-08 and R12-09 after
R12-04. R12-10 after R12-01. R12-11 before any default is changed. R12-12 last.

### R12-01 — Baseline and per-stage measurement

- `TokenLedger` (`backend/app/application/chat/pipeline/ledger.py`): `stage_costs` includes
  `cached_tokens` per stage; every entry carries `provider`, `model`, `credential_source`.
- Langfuse spans for the auxiliary stages (rewrite, rerank, conflict, verifier, refiner)
  through `trace_llm_call` (R11-10).
- Agent path: per-step ledger (the full fix is R13-07; here, count rerank tokens in
  `document_intelligence_tools.py` so the baseline is honest).
- Script `backend/scripts/token_baseline_report.py`: runs the accuracy evaluation set through
  the pipeline and writes tokens and cost per stage (p50, p95), calls per question, cache hit
  rates, and accuracy metrics to `docs/roadmap/V1_2_0_TOKEN_BASELINE.md`.
- Admin usage page: per-stage token chart from `usage_stage_costs.py`.
- Exit: a recorded baseline on the evaluation set. Later packages report their delta against it.

### R12-02 — Utility model profile for auxiliary stages

Auxiliary calls use the chat profile's model (`aux_llm.resolve_aux_route`).

- `TaskType.utility` in the profile enum; `_env_default_for_task` defaults it to the chat
  model, so nothing changes until an organization (or the deployment) sets a cheaper model.
- `resolve_aux_route` takes the stage name and resolves `utility`, with a per-stage override
  setting (`AUX_STAGE_TASK_TYPES`, for example verifier on `chat`).
- Model profiles page: a "Helper tasks" profile with a plain explanation.
- Tests: routing per stage, fallback to chat when unset, governance still applied.

### R12-03 — Dedicated reranker (needs D5)

- Protocol `RerankProvider` in `backend/app/domains/ai/providers/protocols.py`:
  `rerank(query, documents, top_n) -> scores`.
- Adapters: `llm_listwise` (today's behaviour, kept), `api` (a hosted rerank endpoint,
  configured by URL, model, and key; an organization can hold its own key through R11-02 by
  adding the provider to the enum), `local` (an OpenAI-compatible or TEI-style rerank endpoint
  for self-hosted cross-encoders).
- `TaskType.rerank` profile selects the adapter per organization;
  `RERANK_DEFAULT_PROVIDER` keeps `llm_listwise` as the default until the gate in R12-11
  shows the replacement is at least as accurate.
- Rerank score cache in Redis: key `(org, rerank model, sha256(query), chunk_id,
  chunk_hash)`, TTL from settings; invalidated by chunk hash, so no explicit invalidation.
- Cheaper `llm_listwise` in the meantime: candidate text cap from 2000 to a setting (default
  unchanged), early exit when the top vector scores are far apart, `utility` model (R12-02).
- Tests: adapter contract, cache hit and miss, fallback to vector order on provider failure
  (already the behaviour), org isolation of cache keys.
- As implemented: `RERANK_DEFAULT_PROVIDER` already named the listwise reranker's LLM
  provider, so the adapter default is the new `RERANK_DEFAULT_ADAPTER` (`llm_listwise`). The
  protocol takes a `RerankRequest` (query, documents, top_n, model) and returns a
  `RerankResponse` with scores in input order. `llm_listwise` stays inside `RerankService`
  (batching, boundaries, ledger) rather than behind the protocol. The organization key provider
  is `rerank`. The candidate cap setting already existed (`RERANK_DEFAULT_CANDIDATE_CHARS`).
  Agent tools and the evaluation worker stay on `llm_listwise` until they resolve a rerank
  profile (R12-11, R13).

### R12-04 — Prompt layout for provider caching

The generation prompt begins with a per-request random boundary
(`untrusted_context.py`, `prompt_service.py:105`), so no prefix is ever reused.

- New layout: `system` = static rules and output schema (identical for every request with
  the same template version) → cache breakpoint → boundary declaration and retrieved context
  → question. The boundary stays random and stays around untrusted text; only its position
  changes.
- `cache_hints` (R11-04) mark the breakpoint: Anthropic `cache_control`, OpenAI automatic
  prefix caching (stable prefix plus `prompt_cache_key` per organization and template),
  Gemini implicit caching.
- Same treatment for auxiliary prompts (`with_untrusted_rule` appends instead of prepends).
- Safety check: the prompt-injection and context-injection test suites
  (`pytest -m guardrails`) must pass unchanged, and a new test asserts that untrusted text
  never appears before the boundary declaration.
- Ledger records cache read and write tokens; the usage page shows the cached share.
- Exit: cached input tokens are non-zero on repeated questions in the baseline report.
- As implemented: the layout sits behind `PROMPT_CACHE_LAYOUT_ENABLED` (default `false`) until
  R12-11 confirms accuracy. In the user message the question stays before the context (as in
  the legacy template) so a context-window truncation still cuts context, not the question;
  request-specific rules (tree-search strategy, source agreement, answer language) move from
  the rules into a "Request instructions" block after the declaration. Organization-edited
  answer templates are sent whole after the declaration (no safe split point). OpenAI's
  `prompt_cache_key` is a hash of organization id and system text; local OpenAI-compatible
  servers get none. Auxiliary calls without an organization in scope send no key. The static
  answer system message is shorter than the 1024-token minimum most providers need, so the
  exit condition still needs a measured run (and possibly R12-05's leaner prompt or a longer
  static prefix); no figure is recorded here. Cache writes are priced as ordinary input
  tokens in cost estimates.

### R12-05 — Leaner generation prompt and output

- Chunk header from 9 lines to one (`[c3] filename p.4`); ranks and similarity stay in debug
  metadata, not in the prompt. Citation metadata is joined back from the chunk ID after
  generation.
- Output schema drops `text_snippet` from citations; the server fills snippets from the cited
  chunk (also removes a source of fabricated snippet text). API response shape is unchanged.
- `max_tokens` for generation from `CHAT_ANSWER_MAX_OUTPUT_TOKENS` (profile-overridable).
- Context packing (F340) enabled with strategy `balanced` and a default
  `context_budget_max_tokens`, after R12-11 confirms no accuracy loss.
- Replace `len(text) // 4` with a cached tokenizer count where the budget is enforced
  (`context_packer_service.py`, `parent_context_expansion_service.py`).
- Golden transcripts re-recorded; prompt template version bumped so org templates are
  unaffected until they opt in.
- As implemented: the lean prompt sits behind `CHAT_LEAN_PROMPT_ENABLED` (default `false`)
  until R12-11 confirms accuracy, and works in both prompt layouts (R12-04). "Version bump"
  means a second built-in answer prompt (`LEAN_ANSWER_SYSTEM_TEMPLATE`,
  `LEAN_ANSWER_PROMPT_VERSION = 2`) used only when the organization's active template is the
  unedited seeded default; organization-edited templates keep the legacy format, with no
  opt-in path yet (the seeded `prompt_templates` rows are unchanged, so no migration). The
  model cites `{"chunk_id": "c3"}`; `PromptLayout.citation_refs` carries the reference map and
  `LLMService` joins the citation back (`answer_output.resolve_citation_refs`), dropping any
  model snippet, so `ParsedCitation.document_id` is now optional. The agent `ask_documents`
  tool and the evaluation worker keep the legacy prompt (they do not build a layout).
  The stored `prompt_template_version_id` stays the organization's template row; trust
  metadata adds `model.prompt_format` (`lean`/`legacy`) and `model.prompt_format_version`
  (`LEAN_ANSWER_PROMPT_VERSION` or `LEGACY_ANSWER_PROMPT_VERSION`) so R12-11 and audits can
  tell lean answers apart. Tokenizer counts are cached by text digest (no document text held
  in the cache).
  `CHAT_ANSWER_MAX_OUTPUT_TOKENS` defaults to `0` (no limit sent, and the profile's
  `max_tokens`, stored but never sent before, stays unsent); above `0` the profile's value
  wins. `max_completion_tokens` for OpenAI reasoning models is a follow-up. The tokenizer count is behind
  `CHAT_CONTEXT_TOKEN_COUNTER` (`estimate` default, `tokenizer` = `cl100k_base`, cached, with
  the estimate as fallback). Context packing defaults are not changed here (R12-11, R12-12).
  Existing goldens are unchanged (everything is off by default); new lean goldens cover
  grounded, unknown-reference, and tree-search runs. No token figure is recorded until a
  measured run.

### R12-06 — Cheap repair instead of full regeneration

`llm_service.py:175-260` resends the full prompt on a parse failure.

- Step 1: deterministic repair (strip fences, trailing commas, truncated closing braces).
- Step 2: a `utility` call with only the malformed output and the schema.
- Step 3: full regeneration, once, as today.
- Structured output (`response_schema`, R11-04) where the provider supports it, which removes
  most failures.
- Metric `rudix_chat_answer_repairs_total{step,outcome}`.

Implementation notes (R12-06): repair lives in `answer_repair.py` and runs inside
`LLMService._run_with_retry` on a parse failure; `CHAT_ANSWER_REPAIR_ENABLED` defaults to
`true` (steps 1 and 2 are cheaper than the regeneration they replace and `false` restores the
old path), while `CHAT_ANSWER_STRUCTURED_OUTPUT_ENABLED` defaults to `false` until the R12-11
gate. The utility step runs on the helper profile (new pinnable `repair` aux stage), else the
answer's profile; the model step is skipped for output without a `{` or above
`CHAT_ANSWER_REPAIR_MAX_INPUT_CHARS`; a repaired answer may not cite a chunk absent from the
malformed output. The schema is sent non-strict (the lean prompt's optional citation fields
cannot satisfy OpenAI strict mode); a provider that raises `UnsupportedCapabilityError`
is retried without it. Repair tokens are ledger stage `answer_repair`. Agent and evaluation
callers get the deterministic step and the answer-profile model step but no helper profile.

### R12-07 — Adaptive pipeline depth

- Deterministic question classifier (length, entity count, conjunctions, comparison words,
  follow-up markers), in `backend/app/domains/chat/services/question_complexity.py`.
- Simple questions skip rewrite and decomposition; decomposition is capped by complexity
  rather than always allowing 4 sub-queries.
- Verifier runs when confidence is below a threshold, when the answer mode or AI policy
  requires it, or on a sample (for monitoring), instead of on every answer.
- Conflict detection runs only when the retrieved sources disagree on a cheap signal (dates,
  numbers, negation) or policy requires it.
- Every skip is recorded in the activity timeline and trust metadata, so the trust panel
  still explains what ran.
- Settings default to today's behaviour; the gate in R12-11 decides the new defaults.
- As implemented: three switches, `CHAT_ADAPTIVE_REWRITE_ENABLED`,
  `CHAT_ADAPTIVE_VERIFIER_ENABLED`, `CHAT_ADAPTIVE_CONFLICT_ENABLED` (all `false`), so R12-11
  can gate each stage separately; they are deployment settings, not per-organization flags,
  like the other R12 switches. The checks run after the stage gate and can only remove calls.
  "Answer mode or AI policy requires it" means strict verification mode or an AI policy with
  a verification mode (the chat answer modes are `grounded`/`guidance`; guidance answers never
  reach the verifier); planner high-risk questions also keep the verifier. Conflict detection
  also runs for comparison questions, and the "policy" trigger is an AI policy with strict
  verification (the policy has no conflict setting). The verifier sample is deterministic by
  assistant message id. The disagreement signal compares numbers and dates keyed by the
  preceding term and negated question terms; numbers written as words are not compared.
  Trust metadata `pipeline_depth` records every decision, and the trust panel shows it; skips
  reuse `rudix_chat_stage_skipped_total` with new reasons rather than a new metric. No token
  figure is recorded until a measured run.

### R12-08 — Caches

All keys include the organization and are versioned by the org cache version
(`backend/app/core/cache.py`), so document or permission changes invalidate them.

| Cache | Key | Invalidation | Default |
|---|---|---|---|
| Query embedding | Exists; extend to agent tools and the eval worker | TTL | On |
| Rewrite result | org, normalized question, rewrite model, template version | TTL | On |
| Retrieval result | org, user permission fingerprint, scope, query embedding hash, index generation, retrieval settings hash | Org cache version, index generation | On, short TTL |
| Rerank scores | R12-03 | Chunk hash | On |
| Exact answer | org, permission fingerprint, scope, normalized question, answer settings hash, index generation, template and model | Org cache version; never for answers flagged low confidence or not-found | On (D6) |
| Semantic answer | Embedding similarity above a strict threshold within the same key space as exact | Same | Off (D6) |

- Permission fingerprint: hash of the document IDs the user can read in scope (from
  `ResourceContextBatchBuilder`), so a cached answer is never served across different access.
- Cached answers still pass the AI policy post-check and are recorded as usage with zero
  model tokens and `cache_hit=true`; the trust panel shows "served from cache" and the time
  of the original answer.
- Verified answers (F255): turn the shortcut from shadow mode to active behind
  `CHAT_VERIFIED_ANSWER_SHORTCUT_ENABLED`, with its match threshold gated by R12-11.
- Tests: isolation (organization and user access), invalidation on document change and
  permission change, no caching of refusals, policy check on hits.
- As implemented: deployment settings `CHAT_REWRITE_CACHE_*`, `CHAT_RETRIEVAL_CACHE_*`,
  `CHAT_ANSWER_CACHE_*`, `CHAT_SEMANTIC_ANSWER_CACHE_*` (defaults as in the table; TTLs 3600,
  120, 3600 seconds). The permission fingerprint hashes the documents in scope the user may
  read *and* cite (the policy engine's `chat` and `cite` actions over
  `ResourceContextBatchBuilder` contexts) with change markers (`updated_at`, trust status,
  current version, chunk count); document changes invalidate through it rather than through
  an organisation version bump, which would also flush every configuration cache on each
  ingestion status change. A scope above `CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS` (2000) is
  not fingerprinted and not cached. The retrieval key uses the normalised retrieval queries
  with the embedding model and dimensions (which identify the query embedding) instead of a
  hash of the vector, so a hit also skips the embedding call; runs with graph retrieval or a
  failed branch are not cached. The answer lookup runs after the verified-answer shortcut
  (outside the read phase), stores the answer before the AI policy post-check, and writes
  after the persistence commit under the cache version read at lookup. Besides refusals,
  not-found, and low-confidence answers, answers with failed verification or citation
  validation, no citations, a degraded stage, or injection-flagged context are not stored.
  The semantic cache keeps up to 50 question embeddings per key space. The evaluation worker
  embeds through the cache only with a real `QueryRetrievalService`. Metric
  `rudix_chat_result_cache_total{cache,result}`; trust metadata `result_cache`.
  **Not done:** the verified-answer shortcut stays in shadow mode. Serving a card requires a
  numeric `confidence_score` and trust confidence for a human-verified answer, and no value
  may be invented (AGENTS.md); the contract decision (and the R12-11 threshold gate) is open.

### R12-09 — Follow-up questions (accuracy)

No conversation history reaches the model today.

- Condense-question step: for a question in a session with history, a `utility` call (or a
  deterministic pass when no pronoun or ellipsis is detected) rewrites it into a standalone
  question using a rolling session summary plus the last two turns.
- Session summary stored on `ChatSession` (new nullable column, migration), updated every N
  turns by a background task, capped in tokens, redacted like messages.
- History is treated as untrusted input (inside the boundary), and prior citations are not
  reused without retrieval.
- Setting `CHAT_HISTORY_MODE` (`off`, `condense`); default `off` until R12-11.
- As implemented: the `condense` stage runs after the verified-answer shortcut and before the
  answer cache, for grounded questions in an existing session; the standalone question
  (`ChatContext.question`) drives the answer cache key, rewriting, retrieval, and the answer
  prompt, so history never reaches the answer prompt and the answer key needs no history
  part. The deterministic pass is `follow_up_detection.py` (pronouns and demonstratives
  anywhere, follow-up phrases, at most three words or a leading conjunction; EN/DE/ES/FR). The
  model output must be `{"question": ...}` and must pass the prompt-injection guard, else the
  question as asked is used. Settings `CHAT_HISTORY_RECENT_TURNS` (2),
  `CHAT_HISTORY_MESSAGE_MAX_CHARS` (2000), `CHAT_HISTORY_CONDENSE_MAX_OUTPUT_TOKENS` (256),
  `CHAT_HISTORY_SUMMARY_EVERY_TURNS` (4), `CHAT_HISTORY_SUMMARY_MAX_TOKENS` (400),
  `CHAT_STAGE_BUDGET_CONDENSE_MS` (0); new aux stages `condense` and `summary`. The summary
  lives in two nullable columns (`history_summary`, `history_summary_message_count`,
  migration `20261203_0004`); the background task is `chat.history.summarize`, scheduled
  through the outbox by the persist transaction and written with an optimistic coverage check
  plus one `chat.history_summary` usage event. "Redacted like messages" means the inline
  credential and bearer patterns the organisation export applies to messages, plus the
  provider-key mask, at write time. The run's record is usage metadata
  `conversation_history`, not a trust-metadata field (so no golden or frontend change); a
  trust-panel line for "answered as: <standalone question>" is a follow-up. Summary tokens
  are a usage event but do not count toward the organisation's token quota. No accuracy or
  token figure is recorded until a measured run (R12-11).

### R12-10 — Retrieval quality defaults

- Hybrid retrieval (F293) on by default after the gate; RRF weights from the RAG profile.
- Query-time filters from the planner (dates, document type, collection) applied as Qdrant
  payload filters, reducing candidates before rerank.
- Near-duplicate collapse using `chunk_hash` before packing.
- Not-found threshold calibrated on the evaluation set (refusal accuracy), recorded with the
  baseline.

### R12-11 — Evaluation through the real pipeline, and gates

The evaluation worker reimplements retrieve, rerank, and generate
(`backend/app/workers/evaluation/question.py`).

- Run `ChatPipeline` in an evaluation transport (no persistence to user sessions, no quota
  consumption, usage tagged `evaluation`), so rewrite, packing, verifier, and caches are
  evaluated as users experience them. Caches are bypassed by default and enabled in a
  separate "warm" run to measure hit rates.
- Metrics added: tokens per question (input, output, cached), calls per question, cost
  including rerank, repair rate.
- Quality gates (F149): `tokens_per_question_max`, `llm_calls_per_question_max`, and a paired
  rule "cost may drop only if faithfulness, citation accuracy, and refusal accuracy do not
  drop more than the configured tolerance".
- A/B (F304): each default change in this release ships as an experiment variant first.
- CI: nightly accuracy run reports the token metrics; the release quality gate enforces them.
- Implemented (as built): `config.pipeline` (`legacy` default via
  `EVALUATION_PIPELINE_DEFAULT`, or `chat`), `config.cache_mode` (`cold`/`warm`), and
  allow-listed `config.setting_overrides`, the A/B lever. Deviations from the text above:
  the legacy path stays the default (the plan's "new behaviour behind a setting" rule);
  re-ingested chunking comparison targets keep the legacy path (the chat pipeline reads the
  live index only); on the chat path the organisation's chat profile and answer template
  apply instead of the run's pinned evaluation profile and template (the judge keeps the
  run's profile); A/B experiments do not start evaluation runs themselves (F304 never did),
  so a variant's run carries its overrides and the comparison reports token deltas. The
  questions are asked as the user who started the run or, for a service account, as a
  synthetic organisation `admin` principal. Token budgets in
  `ci/config/accuracy_eval_thresholds.yml` stay unset until the R12-01 baseline is measured.

### R12-12 — Defaults, documentation, rollout

- Change defaults only for packages whose gate passed; record each in
  `docs/roadmap/V1_2_0_TOKEN_BASELINE.md` with before and after.
- Update `docs/03_RAG_WORKFLOW.md`, `docs/12_EVALUATION_AND_MONITORING.md`,
  `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md` (cache isolation, prompt layout),
  `.env.example`, `docs/CHANGELOG.md`.
- As implemented: no gate has been run on a measured evaluation set, so no default changed.
  The per-switch record and rollout procedure are in `V1_2_0_ROLLOUT.md`; the package's
  documentation (RAG workflow, evaluation, security, `.env.example`, changelog) was written
  with each package and checked here.

## 4. Exit criteria

- A recorded baseline and a recorded after-state on the same evaluation set.
- Target: at least 50% fewer input tokens per default question with faithfulness, citation
  accuracy, and refusal accuracy within tolerance. The figure is a target until measured.
- Cache isolation tests pass for organization, user access, and document change.
- Guardrail and isolation markers pass with the new prompt layout.

## 5. Risks

| Risk | Mitigation |
|---|---|
| A cheaper helper model lowers verifier quality | Per-stage override; verifier stays on `chat` unless its gate passes |
| Prompt reordering weakens injection defences | Boundary semantics unchanged; guardrail suite plus a position test |
| Cache serves an answer after access was revoked | Permission fingerprint in the key; org cache version bump on permission change |
| Skipped stages hide a regression | Sampled verification; gates on the real pipeline |
| Reranker swap changes ranking behaviour | Adapter behind a profile; A/B before default |
