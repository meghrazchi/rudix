# 1.3.0 defaults and rollout record

Status: `AGENT_RUNTIME_MODE` stays `plan`, but a release with the unchanged environment does
not behave exactly as 1.2.0 does. Active by default: the agent tool cache
(`AGENT_TOOL_CACHE_ENABLED=true`, which also serves the `search_documents` discovery step of
`plan` runs), the per-step usage ledger and the summed `agent.runtime` usage event (R13-07),
and a one-time miss of the chat answer and retrieval caches after deploy, because the
permission fingerprint changed (R13-06). The agent quality gates have not
been run on a stack with a real model, so no measured before or after figure is stated here.

## Switches

| Setting | Package | Default | Meaning |
|---|---|---|---|
| `AGENT_RUNTIME_MODE` | R13-01 | `plan` | `plan` is the fixed keyword plan; `tool_loop` lets the `agentic` model choose tools. Providers without native tools fall back to `plan`. |
| `AGENT_RUN_MAX_TOTAL_TOKENS` | R13-01 | `200000` | Default token budget of a `tool_loop` run (a request may set a lower one). |
| `AGENT_RUN_MAX_COST_USD` | R13-01 | `1.00` | Default cost budget of a `tool_loop` run. |
| `AGENT_TOOL_SPEC_MAX_TOKENS` | R13-02 | `250` | A tool specification over it is not offered to the model. |
| `AGENT_READ_CHUNKS_MAX_TOKENS` | R13-02 | `2000` | Estimated chunk-text tokens one `read_chunks` call returns. |
| `AGENT_HISTORY_KEEP_RECENT_RESULTS` | R13-03 | `4` | Newest tool results kept in full; older ones are compacted. |
| `AGENT_FINAL_ANSWER_MAX_CHUNKS` | R13-04 | `12` | Most retrieved chunks the final answer is generated from. |
| `AGENT_TOOL_LOOP_MAX_REPEATED_CALLS` | R13-05 | `3` | Identical repeated calls that end a run. |
| `AGENT_TOOL_CACHE_ENABLED` / `_TTL_SECONDS` | R13-06 | `true` / `60` | Cross-run cache of two read-only tools; serves `tool_loop` and MCP calls and the `search_documents` discovery step of `plan` runs. |

The plan named `AGENT_COMPACT_AFTER_STEPS`; it does not exist. Compaction is deterministic and
keyed by the number of recent results kept (`AGENT_HISTORY_KEEP_RECENT_RESULTS`).

## Rollout procedure

1. Keep `AGENT_RUNTIME_MODE=plan` in production. `FEATURE_ENABLE_AGENTS` still gates agents
   as a whole.
2. Run the agent evaluation set (R13-08) in the staging environment with `tool_loop`; the CI
   smoke set (`accuracy-smoke.yml`, marker `accuracy_smoke`) and the nightly set
   (`accuracy-eval.yml`, needs `AGENT_EVAL_SET_ID` and `AGENT_QUALITY_GATE_ID`) apply the
   `agent_task_success_min`, `agent_tokens_per_task_max`, and `agent_safety_pass_rate_min`
   gates.
3. When the gates pass, set `AGENT_RUNTIME_MODE=tool_loop` on staging, watch
   `rudix_agent_budget_exhausted_total`, `rudix_agent_run_tokens`, and the cached input token
   count from step 2 of a run (see `docs/12_EVALUATION_AND_MONITORING.md`), then change the
   environment in production.
4. Rollback of the engine is the setting itself: set it back to `plan`. To also take the agent
   tool cache out of the path, as in 1.2.0, set `AGENT_TOOL_CACHE_ENABLED=false`. Runs in flight finish with the engine
   they started with; no data migration is involved (the only migration, the usage ledger
   column, is additive).

Per-organization rollout: the plan asked for `tool_loop` per organization. The engine is an
environment setting (`agent_runtime_mode`), not an organization override, and no organization
override was built. Until one is added, the rollout unit is the deployment. The admin policy
page reports the effective mode (`GET /admin/agent-policy`, owner and admin only).

## Exit criteria status

| Criterion | Status |
|---|---|
| Multi-step question answered by the loop with valid citations within default budgets | Covered by tests with a scripted model; not measured with a real model |
| Cached input tokens non-zero from step 2 | Prefix is stable (snapshot test); the real figure needs a provider run |
| Every tool call in the audit log, the trace, and the usage ledger | Present (R13-07 tests) |
| Agent gates pass on the smoke set in CI | Smoke set and gates present (R13-08); nightly set needs a configured stack |
| Guardrail, isolation, and agent suites pass; MCP exposure unchanged | Present; new tools are API only |

## Follow-ups

- Per-organization `AGENT_RUNTIME_MODE` override, gated by `FEATURE_ENABLE_AGENTS`: not built
  in 1.3.0; track for a later release.
- Release sign-off: after running the R13-08 agent set on staging with a real provider,
  record the measured figures (cached input tokens from step 2, multi-step compare question
  within default budgets) in this file.
