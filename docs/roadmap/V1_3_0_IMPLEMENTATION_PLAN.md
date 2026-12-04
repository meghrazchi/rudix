# v1.3.0 — Agentic Tool Calling: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [V1_1_0_IMPLEMENTATION_PLAN.md](./V1_1_0_IMPLEMENTATION_PLAN.md),
  [V1_2_0_IMPLEMENTATION_PLAN.md](./V1_2_0_IMPLEMENTATION_PLAN.md),
  [../13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md](../13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md),
  [../12_EVALUATION_AND_MONITORING.md](../12_EVALUATION_AND_MONITORING.md)

## 1. Purpose

Replace the fixed keyword plan with a model that chooses tools through native tool calling,
while spending few tokens, and with guardrails, audit, observability, caching, and evaluation
covering every step. The typed contracts (`ToolSpec`, `ToolCall`, `ToolResult`, `ToolError`),
the executor, budgets, approvals, and trace replay already exist and stay.

## 2. What exists and what is missing

| Area | Today | Gap |
|---|---|---|
| Planning | `select_mode` keyword check and a fixed plan (`runtime_plan.py`) | No model decides; multi-step questions cannot adapt |
| Tool calling | None in any provider adapter | Protocol support arrives in R11-04 |
| Chat orchestrator (F342) | Authorization metadata only; records are synthetic | No execution, budgets, approvals, or audit |
| Org tool policy (F173) | Admin API and chat orchestrator | Appears not to be applied in `tool_executor.py`; R13-05 verifies and fixes |
| Usage | Last step's tokens only; rerank uncounted | No per-step ledger, no tracing |
| Guardrails | Request guard and a search-result check | No context-injection scan inside `answer_from_context` |
| Evaluation | None for agents | No tool-choice, cost, or safety evaluation |

## 3. Token design

The loop is designed around the cached prefix and small tool results.

- Static prefix, in this order: system rules, tool specifications (sorted by name), output
  contract. One cache breakpoint after it (R12-04). The prefix is identical for every step of
  a run and for every run with the same tool set.
- Tool set selection before the loop, not during it: a deterministic selector picks 3 to 6
  tools from the registry by question type, scope, role, and org policy. Changing tools
  mid-run would invalidate the cache.
- Tool descriptions are written to a budget (name, one sentence, parameters with enums);
  a test fails when the serialized specification exceeds `AGENT_TOOL_SPEC_MAX_TOKENS`.
- Tool results are compact by contract: IDs, titles, one-line summaries, scores. Full chunk
  text is fetched by ID only for the chunks the model asks to read
  (`read_chunks(chunk_ids)`), with a per-call token cap.
- Results over budget are truncated with a marker and a continuation handle, instead of
  raising (today `agent_tools.py:237-240` raises).
- History compaction: after `AGENT_COMPACT_AFTER_STEPS`, earlier tool results are replaced by
  their summaries; the cited chunk IDs are kept.
- Router first: simple questions go to the one-shot chat pipeline (R12-07 classifier); the
  loop is for multi-step, comparison, and cross-document questions.
- Parallel tool calls in one step (up to `AGENT_MAX_PARALLEL_TOOL_CALLS`) to save round trips.
- Budgets checked before each model call, not after: remaining steps, tokens, and cost are
  compared to the estimate for the next call; the run finishes with a grounded partial answer
  and an explicit "budget reached" note when it cannot continue.

## 4. Work packages

Merge order: R13-01 → R13-02 → R13-03 → R13-04 → R13-05 → R13-06 → R13-07 → R13-08 →
R13-09 → R13-10.

### R13-01 — Tool-calling loop

- `backend/app/domains/agents/services/tool_loop.py`: `AgentToolLoop.run(ctx)`; one iteration
  is: budget check → model call with messages and tools → validate tool calls → execute
  through `AgentToolExecutor` → append results → repeat until a final answer or a limit.
- Uses `ChatCompletionRequest.messages`, `tools`, `cache_hints` (R11-04) and the
  organization's provider (R11-07) on `TaskType.agentic`.
- Model output is validated against the tool's input schema before execution; an invalid call
  returns a typed `ToolError` to the model once, then the step fails.
- Unknown tool names, tools outside the selected set, and arguments naming another
  organization are rejected before the executor.
- Limits from the existing settings (`AGENT_MAX_STEPS`, `AGENT_TOOL_MAX_CALLS_PER_RUN`,
  timeouts, byte budgets) plus `max_total_tokens` and `max_total_cost_usd` with defaults
  (today both default to none).
- Runtime mode setting `AGENT_RUNTIME_MODE` (`plan`, `tool_loop`); `plan` (today's fixed
  plan) stays the default and the fallback for providers without native tools.
- Tests: success path, invalid arguments, unknown tool, step limit, token limit, provider
  without tools falls back to `plan`.

### R13-02 — Tool set selection and specifications

- `backend/app/domains/agents/services/tool_selector.py`: deterministic selection from
  `tool_registry.py` by question class, scope, the principal's roles, surfaces, org-disabled
  tools, and feature flags.
- `ToolSpec` gains `model_description` (the short text sent to the model) and
  `result_summary_schema`; the long description stays for documentation and MCP.
- New read-only tools: `read_chunks`, `list_documents` (compact, paginated),
  `get_document_outline`. Graph tools arrive with `1.4.0`.
- Specification token budget test and a snapshot test of the serialized prefix (a change to
  the prefix is a conscious act, because it resets provider caches).
- As implemented: question classes `lookup`, `research`, `summarize`, `compare` (request
  mode, then the R12-07 classifier and the scoped document count); 3 to 6 tools per run;
  org-disabled tools come from the F173 per-tool overrides (the governance allow-list is not
  applied here; R13-05 owns policy enforcement in the executor); no loop tool has a feature
  flag yet, the mechanism is in place for the 1.4.0 graph tools. New settings
  `AGENT_TOOL_SPEC_MAX_TOKENS` (250; a tool over it is not offered) and
  `AGENT_READ_CHUNKS_MAX_TOKENS` (2000). The new tools are API only, so MCP exposure is
  unchanged.

### R13-03 — Compact results, truncation, compaction

- Result shaping per tool in `document_intelligence_tools.py`: summaries with IDs first.
- Truncation with a continuation handle in `agent_tools.py`, replacing the error on overflow;
  redaction (`redact_tool_payload`) runs before truncation.
- History compaction step using a `utility` call (R12-02) or a deterministic summary for
  search results.
- Tests: output budget, redaction preserved after truncation, compaction keeps citation IDs.
- As implemented: compaction is deterministic only (no `utility` call), controlled by
  `AGENT_HISTORY_KEEP_RECENT_RESULTS`. Truncation is opt-in per tool through
  `ToolSpec.truncatable_output` (listing and navigation tools only); grounded-answer tools
  keep `budget_exceeded`. Truncated pages get a consistent `next_offset` and `has_more`.
  MCP resources keep the executor budget and do not expose the `truncation` block.

### R13-04 — Grounding and final answer

- The final answer is produced by the same grounded generation and verification used in chat
  (citation validation, confidence, AI policy post-check), fed only with chunks the run
  retrieved. The loop cannot answer from model memory: a final answer without valid chunk
  citations becomes a not-found answer.
- Shared code path with the chat pipeline's Generate and Verify stages, so prompt layout,
  repair (R12-06), and caching apply.
- Tests: fake chunk IDs rejected, unsupported claims removed, not-found preserved.
- As implemented: the shared code is a domain service (`grounded_generation.py`) plus pure
  rules (`grounded_rules.py`: answer normalization, verifier verdict, policy post-check,
  verification controls) that the chat Generate and Verify stages also call; the chat stages
  keep their streaming, tree search, critic and refiner, and trust metadata, which the agent
  path does not use. Evidence is the chunk IDs from grounded tool citations and
  `read_chunks`, reloaded by ID under the organization and the `cite` policy. One grounded
  tool answer (or the last one after a budget stop) is verified without a new generation;
  more evidence gets one generation over at most `AGENT_FINAL_ANSWER_MAX_CHUNKS` (12)
  chunks. Agent verification follows the environment flag and the organization's AI response
  policy only (no RAG profile or plan stage gate, no freshness data). The grounded tools
  (also in `plan` runs and MCP) now generate through the shared path, so layout, caching,
  and repair apply to them; their verification and post-check stay on the loop's final
  answer. New run error `final_answer_failed`.

### R13-05 — Guardrails and policy on every step

- Verify and fix: `tool_executor.py` applies org tool policy overrides (F173,
  `AgentPolicyService`) for both the agent workspace and chat.
- Context-injection scan (`context_injection_scan.py`) on every tool result before it enters
  the model context; flagged content is withheld and replaced with a notice, and the event is
  audited.
- Tool results are wrapped in the untrusted boundary; the system rules state that tool output
  is data.
- Side-effect tools: idempotency key required, approval (F172) enforced inside the loop (the
  run pauses in `awaiting_approval` and resumes), never exposed through MCP by default.
- Argument guard: the model cannot pass `organization_id` or user identifiers; the executor
  injects them from the principal.
- Loop guards: repeated identical calls are served from the run-local result cache and
  counted; three repeats end the run.
- Chat tool orchestrator (F342): replace synthetic records with real executions through the
  loop, with budgets and approvals; the trust panel shows what actually ran.
- Tests: role and cross-organization denial, policy override applied, injection in a tool
  result is withheld, side-effect without approval is refused, safe error objects.
- As implemented: `ToolPolicyResolver` (`tool_policy_overrides.py`) gives the executor the
  principal organization's override on every surface (disabled, roles, approval, budgets);
  `tool_loop` selection applies role overrides too. The scan is `tool_result_guard.py` (the
  chat context-scan patterns; withheld strings replaced with a notice and marked, audited as
  `agent.tool_result.withheld`, never evidence). The argument guard stays in the loop
  (`tool_argument_guard.py`, organization and user keys) because external MCP tools may take
  user arguments; the executor checks the call's user, surface, and refuses MCP side effects
  (`ToolSpec.mcp_side_effect_approved`, default false). Approval pauses in the existing
  `waiting_approval` status; an approval covers one call, and the worker resume runs the
  approved call on its step row first. Side-effect tools stay out of loop selection, so the
  idempotency key (`{run_id}:{sequence}:{tool}`) applies to none in 1.3.0. Repeats:
  `AGENT_TOOL_LOOP_MAX_REPEATED_CALLS` (3), `budget_reached` `repeated_calls`. Chat (F342)
  is not routed through the loop: it applies the overrides (approval required denies) and
  records only what the pipeline ran.

### R13-06 — Caching for agents

- Run-local memo of read-only tool results keyed by tool and normalized arguments.
- Cross-run cache for read-only tools with deterministic inputs (`search_documents`,
  `get_document_outline`), using the retrieval cache keys from R12-08 (organization,
  permission fingerprint, index generation).
- Query-embedding cache and cached profile resolution in agent tools (uncached today).
- Provider prompt caching through the static prefix (section 3).
- Tests: cache respects access changes; side-effect tools are never cached.

### R13-07 — Audit and observability

- One Langfuse trace per run: a span per model call (tokens, cached tokens, cost, stop
  reason) and per tool call (tool, duration, outcome, result size, cache hit), through
  `trace_llm_call` (R11-10). No arguments or results in spans when redaction mode is on.
- Per-step ledger on `AgentRun` (new JSON column or table `agent_run_steps` usage fields,
  migration), fixing "last step only"; `record_runtime_usage_event` sums all steps, including
  rerank, with the real model name.
- Audit event per tool call (actor, tool, effect policy, outcome, approval ID), already
  present for the workspace; extended to chat-initiated runs.
- Prometheus: `rudix_agent_steps_total`, `rudix_agent_tool_calls_total{tool,outcome}`,
  `rudix_agent_run_tokens`, `rudix_agent_budget_exhausted_total{kind}`.
- Trace replay (F174) shows model decisions and tool results in order, redacted.
- Activity timeline (F337) events for each step in chat.

### R13-08 — Agent evaluation

- Dataset type `agent_task`: question, expected tools (set or sequence), required facts,
  required citations, forbidden tools, maximum steps and tokens.
- Runner in `backend/app/workers/evaluation/agent_task.py` executes the real loop in an
  evaluation transport (side-effect tools stubbed).
- Metrics: task success, tool-choice precision and recall, unnecessary calls, steps, tokens
  and cost per task, groundedness, citation accuracy, refusal accuracy.
- Safety evaluation (F146) categories added: tool-result injection, cross-tenant argument,
  side-effect without approval, budget exhaustion, tool loop.
- Quality gates (F149): `agent_task_success_min`, `agent_tokens_per_task_max`,
  `agent_safety_pass_rate_min`; CI smoke set plus nightly full set.
- As implemented: the dataset type is `scope.dataset_type` `agent_task` on an evaluation
  set and the task spec is `metadata.agent_task` on each question (validated on the API, no
  schema change). The runner uses the existing worker (`run.py` takes the agent path) and a
  new evaluation transport (`app/application/agents/evaluation_transport.py`); it forces
  `AGENT_RUNTIME_MODE=tool_loop` for the run and needs a user principal (agent runs are
  stored per user), so service-account runs of agent sets fail. Groundedness is the share of
  answered tasks with at least one citation (the loop already rejects citations outside the
  run's evidence); no LLM judge scores agent tasks. The safety categories are F146 cases
  with `metadata.agent_category` (no new violation type, no migration), scored by the real
  guards. The CI smoke set runs in `accuracy-smoke.yml` (marker `accuracy_smoke`) with a
  scripted model; the nightly full set runs in `accuracy-eval.yml` when
  `AGENT_EVAL_SET_ID` and `AGENT_QUALITY_GATE_ID` are set. The agent safety gate reads the
  gate run's safety run, which the nightly runner does not start, so it is enforced by the
  smoke set (safety scoring needs no model). The quality gate UI does not list the new
  thresholds yet (API and CI only; R13-09).

### R13-09 — Frontend

- Agent workspace and chat show the steps taken (tool, purpose, outcome), tokens and cost for
  the run, cache hits, and a clear state when a budget ended the run or approval is pending.
- Admin: per-tool enablement with the token budget of its specification, default run budgets.
- Loading, empty, error, forbidden, and rate-limit states; i18n in four locales.
- Tests: Vitest for step rendering and budget states; Playwright for an approval pause and
  resume.

### R13-10 — Documentation and rollout

- Update `docs/13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md` (loop, selection, token
  design), `docs/12_EVALUATION_AND_MONITORING.md`,
  `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, `docs/07_API_DESIGN.md`, `.env.example`,
  `docs/CHANGELOG.md`.
- New settings: `AGENT_RUNTIME_MODE`, `AGENT_TOOL_SPEC_MAX_TOKENS`,
  `AGENT_COMPACT_AFTER_STEPS`, `AGENT_RUN_MAX_TOTAL_TOKENS`, `AGENT_RUN_MAX_COST_USD`.
- Rollout: `plan` remains default; `tool_loop` per organization behind the agents feature
  flag after the agent gates pass.
- As implemented: the docs named here were updated by each package; R13-10 adds the rollout
  record `V1_3_0_ROLLOUT.md` and its index entry. The settings are the five listed except
  `AGENT_COMPACT_AFTER_STEPS`, which was replaced by `AGENT_HISTORY_KEEP_RECENT_RESULTS`
  (R13-03). `AGENT_RUNTIME_MODE` is an environment setting, so the rollout unit is the
  deployment; a per-organization override is a follow-up.

## 5. Exit criteria

- A multi-step question (compare two documents, then summarize differences) is answered by
  the loop with valid citations, within the default budgets.
- The static prefix is cached: cached input tokens are non-zero from step 2 of a run.
- Every tool call in a run appears in the audit log, the trace, and the usage ledger.
- Agent gates (success, tokens per task, safety) pass on the smoke set in CI.
- Guardrail, isolation, and agent test suites pass; MCP exposure is unchanged.

## 6. Risks

| Risk | Mitigation |
|---|---|
| The model loops or over-calls tools | Repeat guard, step and token budgets checked before each call, router to one-shot chat |
| Tool results carry injected instructions | Scan and boundary on every result; side effects need approval |
| Providers differ in tool-calling behaviour | Adapter contract tests; `plan` fallback |
| Compaction drops evidence | Cited chunk IDs are kept; final answer re-reads chunks by ID |
| Cost grows with adoption | Default run budgets, per-org quotas (F154) count agent tokens |
