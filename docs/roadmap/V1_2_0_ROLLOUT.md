# 1.2.0 defaults and rollout record

Status: no default was changed by R12-12. A default may change only for a package whose
evaluation gate passed on a measured run (plan section R12-12). No measured run exists yet:
the token baseline (`V1_2_0_TOKEN_BASELINE.md`) is still "not recorded", and the quality gate
token budgets in `ci/config/accuracy_eval_thresholds.yml` are unset. No before or after figure
is stated here because none was measured.

`V1_2_0_TOKEN_BASELINE.md` is overwritten by `backend/scripts/token_baseline_report.py`, so
the per-default record lives in this file.

## Default changes

| Setting | Package | Default now | Gate result | Change |
|---|---|---|---|---|
| `AUX_STAGE_TASK_TYPES` / utility profile | R12-02 | unset (chat model) | not run | none |
| `RERANK_DEFAULT_ADAPTER` | R12-03 | `llm_listwise` | not run | none |
| `RERANK_SCORE_CACHE_ENABLED` | R12-03 | `true` (only active with a dedicated adapter) | not run | none |
| `PROMPT_CACHE_LAYOUT_ENABLED` | R12-04 | `false` | not run | none |
| `CHAT_CONTEXT_TOKEN_COUNTER` | R12-05 | `estimate` | not run | none |
| `CHAT_LEAN_PROMPT_ENABLED` | R12-05 | `false` | not run | none |
| `CHAT_ANSWER_REPAIR_ENABLED` | R12-06 | `true` (shipped on, replaces a dearer path) | not run | none |
| `CHAT_ANSWER_STRUCTURED_OUTPUT_ENABLED` | R12-06 | `false` | not run | none |
| `CHAT_ADAPTIVE_REWRITE_ENABLED`, `_VERIFIER_`, `_CONFLICT_` | R12-07 | `false` | not run | none |
| `CHAT_REWRITE_CACHE_ENABLED`, `CHAT_RETRIEVAL_CACHE_ENABLED`, `CHAT_ANSWER_CACHE_ENABLED` | R12-08 | `true` (decision D6) | isolation tests only | none |
| `CHAT_SEMANTIC_ANSWER_CACHE_ENABLED` | R12-08 | `false` (D6) | not run | none |
| `CHAT_VERIFIED_ANSWER_SHORTCUT_ENABLED` | R12-08 | `false` | not run | none |
| `CHAT_HISTORY_MODE` | R12-09 | `off` | not run | none |
| `FEATURE_ENABLE_HYBRID_RETRIEVAL` | R12-10 | off | not run | none |
| `CHAT_QUERY_FILTERS_ENABLED` | R12-10 | `false` | not run | none |
| `EVALUATION_PIPELINE_DEFAULT` | R12-11 | `legacy` | n/a | none |
| `CHAT_ANSWER_REPAIR_MODEL_ENABLED` | R12-06 | `true` | not run | none |
| `CHAT_NEAR_DUPLICATE_COLLAPSE_ENABLED` | R12-10 | `false` | not run | none |
| `CHAT_QUERY_EMBEDDING_PREFETCH_ENABLED` | R12-10 | `false` | not run | none |
| `EVALUATION_SETTING_OVERRIDES_ENABLED` | R12-11 | `true` (needs a one-task-per-process eval worker) | n/a | none |

When a gate passes, change the default in `backend/app/core/settings/*` and `.env.example`,
add a row here with the measured before and after (tokens per question, cost, faithfulness,
citation accuracy, refusal accuracy), and add a `docs/CHANGELOG.md` line with a deprecation
note (the previous value stays reachable through the same setting).

## Rollout procedure per switch

1. Record the baseline: run `token_baseline_report.py` on the accuracy evaluation set.
2. Run the same set through the chat pipeline (`config.pipeline = "chat"`) with the switch in
   `config.setting_overrides` (an A/B variant, F304), cold cache mode.
3. Apply the paired quality gate: tokens or cost may drop only if faithfulness, citation
   accuracy, and refusal accuracy stay within the configured tolerance.
4. Set the `tokens_per_question_max` and `llm_calls_per_question_max` budgets from the measured
   after-state.
5. Enable on staging, watch the metrics named in `docs/12_EVALUATION_AND_MONITORING.md`, then
   change the default in a release.

Rollback of any switch is the setting itself; no data migration is involved. The caches expire
by TTL and by the organization cache version.

## Exit criteria status

| Criterion | Status |
|---|---|
| Baseline and after-state recorded on one evaluation set | Open: needs a stack with a real model |
| At least 50% fewer input tokens per default question | Target, not measured |
| Cache isolation tests (organization, user access, document change) | Present (R12-08 tests) |
| Guardrail and isolation markers with the new prompt layout | Present (R12-04 tests) |
