# v1.8.0 - Evaluation Runs: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned
- `Last Updated`: 2026-12-03
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [V1_2_0_IMPLEMENTATION_PLAN.md](./V1_2_0_IMPLEMENTATION_PLAN.md) (R12-11),
  [V1_3_0_IMPLEMENTATION_PLAN.md](./V1_3_0_IMPLEMENTATION_PLAN.md) (R13-08),
  [../12_EVALUATION_AND_MONITORING.md](../12_EVALUATION_AND_MONITORING.md),
  [../07_API_DESIGN.md](../07_API_DESIGN.md)

## 1. Purpose

An evaluation run finishes for a dataset of any size, can be watched, cancelled, resumed, and
repeated, and produces numbers that can be trusted: tied to a fixed dataset version and a
recorded configuration, with errors separated from quality, with uncertainty stated, and
comparable between runs. Quality gates, A/B tests, and the later releases' measurements all
read these runs.

Datasets, quality gates (F149), run comparison (F148), A/B tests (F304), and safety
evaluations (F146) exist and are kept. This plan rebuilds the run itself.

## 2. What exists today (verified on the baseline)

| # | Fact | Where | Consequence |
|---|---|---|---|
| 1 | One Celery task runs the whole run, with a soft time limit of 1500 s | `backend/app/workers/evaluation/tasks.py`, `backend/app/core/settings/worker_platform.py` | A large dataset or several targets cannot finish |
| 2 | Every attempt first deletes all results of the run | `_clear_stale_results` in `backend/app/workers/evaluation/run.py` | A retry restarts from zero and repeats every model call |
| 3 | Statuses are `queued`, `running`, `completed`, `failed`; `failed` only when every question failed | `backend/app/models/evaluation.py`, `tasks.py` | No cancel; a run with 90% errors is `completed` |
| 4 | Failed questions are left out of the averages | `evaluate_target` in `backend/app/workers/evaluation/target.py` | Scores look better when hard questions error |
| 5 | Results are stored for the first target only; other targets keep a summary | `persist=target_index == 0` in `target.py` | Comparison targets cannot be inspected per question |
| 6 | The run reads the dataset's current questions and records no dataset version | `_load_context` in `run.py` | Editing a dataset changes what an old run meant |
| 7 | The summary is stored inside the run's `config` JSON | `_persist_summary` in `run.py` | Input and output are mixed; no indexed totals |
| 8 | No progress field; the page polls the run detail | `frontend/src/components/evaluations/EvaluationsPage.tsx` | The user sees `running` until the end |
| 9 | Run history in the UI is kept in browser storage, 30 entries | `frontend/src/components/evaluations/evaluation-history-storage.ts` | History differs per browser although `GET /evaluations/runs` exists |
| 10 | The judge is off by default; scores then come from text heuristics | `EvaluationMetricOptions` in `evaluation_metrics_service.py` | Faithfulness and relevance are approximations unless enabled |
| 11 | The judge is one prompt returning two numbers, with no rubric version, no reasoning, no calibration | `backend/app/workers/evaluation/judge.py` | Judge quality is unknown and cannot be tracked |
| 12 | A question has one expected document and page; "should refuse" means "no expected answer" | `EvaluationQuestion`, `score_question` | Multi-source questions and intended refusals cannot be expressed |
| 13 | `expected_document_id` is set to null when the document is deleted | `EvaluationQuestion` foreign key | The question silently loses its reference |
| 14 | Averages only; no confidence interval, no significance test, no per-tag breakdown | `summarize_run`, `backend/app/workers/evaluation/comparison.py` | A difference between two runs may be noise |
| 15 | Model calls of a run write no usage events; cost exists only in each result's `details` | `backend/app/workers/evaluation/question.py` | No per-run cost total, no budget, no tracing |
| 16 | Question concurrency defaults to 1 | `EVALUATION_MAX_CONCURRENT_QUESTIONS` | Slow runs; hits fact 1 sooner |
| 17 | Result details hold 400-character chunk snippets and are returned to `member` and `viewer` without a document access check | `_serialize_chunk` in `question.py`, `get_evaluation_run_detail` | A user can read text from documents they cannot open |
| 18 | The runner reimplements retrieve, rerank, generate instead of using `ChatPipeline` | `question.py` | Already planned in R12-11 |
| 19 | `evaluation_runs` and `evaluation_results` have no `organization_id`; tenant scope comes from the dataset join | ORM metadata | No row-level security on run data |

## 3. Position in the roadmap

- R12-11 (run through `ChatPipeline`) and R13-08 (agent tasks) stay in their releases. This
  plan gives them one interface to plug into (R18-03) so neither builds a second runner.
- R12-01 records a baseline from evaluation runs. Recommended: deliver R18-01 to R18-04
  before `1.2.0` starts measuring, and the rest in this release. If this release keeps its
  number and order, `1.2.0` measures with the current runner and its baseline is re-recorded
  after R18-05.

## 4. Decisions (recommended options; see overview section 5)

| Decision | Option taken | Fallback |
|---|---|---|
| D17 Schedule | Reliability packages (R18-01 to R18-04) before `1.2.0` | Whole release after `1.7.0` |
| D18 Judge model | A separate judge profile; a warning and a flag on the run when judge and answer model are the same | Same profile as today |
| D19 Human labels | A small labelled calibration set per organization, built in the UI, used to report judge agreement | Judge unverified, stated on every run |
| D20 Statistics | Bootstrap confidence intervals and paired tests implemented with the standard library | Add `scipy` (needs approval) |
| D21 Snippet visibility | Run detail shows chunk text only to users who can open the document; others see metadata | Restrict run detail to `owner` and `admin` |
| D22 In-app schedules | Recurring runs per dataset, off by default | Keep scheduling in CI only |

## 5. Work packages

Merge order: R18-01 → R18-02 → R18-03 → R18-04 → R18-05 → R18-06 → R18-07 → R18-08 → R18-09
→ R18-10 → R18-11 → R18-12.

### R18-01 - Run data model

Additive migration with downgrade; existing rows are backfilled, existing columns stay.

- `evaluation_runs`: `organization_id` (backfilled from the dataset, RLS registered),
  `dataset_version_id`, `executor` (R18-03), `outcome` (`passed`, `completed_with_errors`,
  `failed`, `cancelled`, `budget_exceeded`), `summary` (JSON), counters (`items_total`,
  `items_done`, `items_errored`), token and cost totals, `error_code`, `triggered_by`
  (`user`, `service_account`, `schedule`, `ci`), `idempotency_key`, `config_hash`,
  `fingerprint` (JSON), `heartbeat_at`, `cancel_requested_at`, `parent_run_id` (for re-runs).
- Status gains `cancelling` and `cancelled` only. A run that finished with some errors stays
  `completed` and carries `outcome`, so existing clients and the CI runners keep working.
- New table `evaluation_run_items`: one row per run, target, question, and trial. Columns:
  question snapshot hash, `status` (`pending`, `running`, `scored`, `errored`, `skipped`),
  `attempt`, `error_code`, timings. Unique on `(run, target_index, question, trial)`.
- `evaluation_results`: `organization_id`, `run_item_id`, `target_index`, `trial`, tokens,
  cost, judge fields; unique on `run_item_id` so writing a result is an upsert.
- `summary` is written to the new column and mirrored at `config.metrics_summary` for one
  release, because the API and the frontend read it there.
- Fingerprint: application version, dataset version, executor, prompt template version, RAG
  and chunking profile versions, model identifiers, embedding model, index generation,
  judge prompt version, and a hash of the retrieval settings. Two runs are comparable only
  when the report says which of these differ.
- Data safety: additive; the backfill is batched and repeatable; downgrade drops only what
  the migration added.

### R18-02 - Orchestration

Replaces the single long task. The task name `evaluations.run` stays as the entry point.

- Plan step: pin the dataset version, create the run items, estimate cost, then enqueue.
- Work step: items run in batches sized to stay well inside the task time limit; each batch
  takes only `pending` items and marks them atomically, so two workers never run one item.
- Finalize step: aggregates, sets status and outcome, notifies. Runs once, guarded by a
  status transition.
- Resume: a retried or redelivered batch continues from the remaining items. Nothing is
  deleted. `_clear_stale_results` is removed.
- Item retries: transient provider errors (rate limit, timeout, overload) retry with backoff
  and jitter up to `EVALUATION_ITEM_MAX_ATTEMPTS`; permanent errors mark the item `errored`
  with a safe error code.
- Cancel: `cancel_requested_at` is checked between items; running items finish, pending
  items become `skipped`.
- Stuck runs: batches update `heartbeat_at`; a periodic task re-enqueues or fails runs with
  no heartbeat past a threshold.
- Limits from settings: concurrent items per run, concurrent runs per organization, maximum
  items per run, maximum cost and tokens per run (run stops with `budget_exceeded`).
- A run fails when its error rate exceeds `EVALUATION_MAX_ERROR_RATE`, not only when every
  item fails.
- Evaluation index cleanup stays guaranteed per target, including on cancel and failure.
- Tests: kill a worker mid-batch and resume; duplicate delivery; cancel; budget stop; stuck
  run recovery; no duplicate results after any of them.

### R18-03 - Executor interface

- Protocol `QuestionExecutor` in `backend/app/domains/evaluations/executors/`: takes a
  question snapshot and a target, returns answer, citations, retrieved and selected chunks,
  token ledger, timings, and a typed error.
- `legacy_rag`: today's code from `question.py`, moved behind the protocol unchanged.
- `chat_pipeline` is delivered by R12-11 and `agent_task` by R13-08, both against this
  protocol.
- Every executor runs with caches bypassed, temperature 0, and a seed where the provider
  supports one. Option `trials` (default 1) repeats each item to measure variance.
- Evaluation never writes to user chat sessions and never consumes the chat quota.

### R18-04 - Dataset rules for runs

- A run pins a published dataset version and reads questions from its snapshot. A draft can
  be run only with `allow_draft`; such a run is marked and cannot be used by a gate.
- Question fields, additive: `expected_sources` (list of document, page, and optional chunk
  references), `expected_behavior` (`answer`, `refuse`, `clarify`), `required_facts`,
  `forbidden_content`, `tags`, `weight`, `split` (`dev`, `test`). The single expected
  document and page keep working and are read as a one-element list.
- Reference health: a question whose expected document was deleted or re-versioned is
  flagged in dataset validation and reported in the run as `reference_missing`, not scored
  as a miss.
- Validation before a run: empty dataset, duplicate questions, missing references,
  inaccessible documents, language fields.
- Gates read the `test` split; tuning uses `dev`.

### R18-05 - Metrics and statistics

- Retrieval, against all expected sources: hit rate, MRR, recall and precision at k, nDCG.
- Answer: faithfulness (share of claims supported by the selected chunks), correctness
  against `required_facts` and the expected answer, relevance, citation precision and
  recall, language match.
- Refusal: precision and recall against `expected_behavior`, replacing the single accuracy
  figure (kept as an alias for one release).
- Operations: latency p50 and p95 per stage, tokens, model calls, cost per item.
- Aggregation: every metric reports its value, the number of items scored, and a bootstrap
  confidence interval. Errored and skipped items are counted and shown next to every
  aggregate, never dropped silently. A metric that cannot be computed is null, not zero.
- Breakdowns by tag, language, document type, difficulty, and expected behavior.
- Tests: metric functions against hand-computed cases; aggregates with errored items.

### R18-06 - Judge

- Task profile for the judge, resolved like other task profiles; the run records judge
  provider, model, and prompt version. Same model as the answer model sets a flag on the run.
- One versioned rubric per metric under `backend/app/domains/evaluations/judge/`, with
  structured output validated by schema: per-claim verdicts and a short rationale, then the
  score. Invalid output is retried once, then recorded as `judge_error` for that metric.
- Retrieved text stays inside the existing untrusted-context boundary.
- Judge results are cached by a hash of rubric version, model, question, answer, and
  context, so a resumed or repeated run does not pay twice.
- Calibration (D19): a labelled set of answers with human scores; each judge configuration
  reports agreement with it. Gates can require a minimum agreement.
- Human review: a reviewer can override an item's score with a reason; overrides are stored
  beside the judge score, never over it, and aggregates state which they use.
- Heuristic scores stay available and are labelled `heuristic` everywhere they appear.

### R18-07 - Comparison, baselines, and gates

- Comparison is paired: same dataset version, same items, scored in both runs. The report
  lists fingerprint differences first.
- For each metric: difference, confidence interval, and a paired significance test. A
  regression is flagged only when the interval excludes zero and the drop exceeds the
  configured tolerance.
- A reference run can be pinned per dataset; new runs compare against it by default.
- Per-question diff: items that changed between pass and fail, with both answers.
- Quality gates (F149) read the new summary and refuse to evaluate a run that is on a draft,
  has an error rate above the threshold, or lacks the minimum number of scored items.
  Existing gate definitions keep working.

### R18-08 - Cost, usage, and tracing

- Every model call of a run writes a usage event tagged `evaluation` with the run ID, counted
  against the evaluation quota only. Run totals are kept on the run.
- Pre-run estimate (items, calls, tokens, cost range) shown before start; the estimate is
  labelled as an estimate.
- One trace per item linked to the run, through `trace_llm_call` when R11-10 is present.
- Metrics: runs by outcome, items by status, item duration, queue wait, judge errors, cost.
  Alerts for stuck runs and high item error rate.
- Logs carry IDs, counts, and codes; no question, answer, or document text.

### R18-09 - API

All additive; existing routes and response fields stay.

| Route | Purpose |
|---|---|
| `POST /evaluations/run` | Gains `dataset_version`, `executor`, `trials`, `max_cost_usd`, `allow_draft`, `dry_run` (returns the estimate), and the `Idempotency-Key` header |
| `GET /evaluations/runs/{id}` | Gains progress, outcome, totals, fingerprint |
| `GET /evaluations/runs/{id}/items` | Items with filters (status, target, tag, changed against reference), keyset pagination |
| `POST /evaluations/runs/{id}/cancel` | Request cancellation |
| `POST /evaluations/runs/{id}/retry` | Re-run errored items only |
| `POST /evaluations/runs/{id}/rerun` | New run with the same configuration |
| `GET /evaluations/runs/{id}/export` | Streamed CSV or JSON |
| `PUT /evaluation-sets/{id}/reference-run` | Pin the reference run |
| `POST /evaluations/runs/{id}/items/{item_id}/review` | Human override |

- Run detail applies D21: chunk snippets only for documents the caller can open.
- Permissions: view, run, and review are separate; service accounts keep
  `evaluations:run`. Cross-organization access returns `404`.
- CI runners (`accuracy-eval.yml`, `quality-gate.yml`) are updated to read `outcome`.

### R18-10 - Frontend

- Start dialog: dataset version, targets, executor, judge, trials, estimate, budget.
- Run page: progress by target, live through a realtime event with polling as fallback,
  cancel, retry errored, re-run, export.
- Results: item table with filters, per-item view (answer, citations, retrieved chunks,
  judge rationale, timings, error), breakdowns, confidence intervals, heuristic and judge
  labels.
- Compare: fingerprint differences, metric table with significance, per-question diff.
- History from the server; the browser-storage history is read once for migration and then
  removed after one release.
- Calibration and review screens (D19). Loading, empty, error, forbidden, and rate-limit
  states; role-aware actions; four locales.

### R18-11 - Scheduled runs (D22)

- `evaluation_schedules`: dataset, configuration, cron expression, owner, enabled. A periodic
  task starts due runs through the same workflow as the API, with `triggered_by = schedule`
  and the same quotas and budgets.
- Notification on regression against the reference run.

### R18-12 - Tests, documentation, rollout

- Tests: backend unit and integration for every package; isolation (marker `isolation`) for
  runs, items, results, exports, and snippets; a recorded-provider end-to-end run with no
  network; Playwright for start, progress, cancel, results, compare.
- Scale: a large dataset with several targets finishes within worker limits; duration and
  memory recorded as the baseline.
- Flag `evaluation_run_engine_v2` (F159 precedence), default off; runs already in progress
  finish on the old path; the old path is removed one release after the flag defaults on.
- New tables and columns are classified in the portability registry (R17-01) when present.
- Update `docs/12_EVALUATION_AND_MONITORING.md`, `docs/07_API_DESIGN.md`,
  `docs/06_DATABASE_SCHEMA.md`, `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md` (snippet
  access), `backend/README.md`, `frontend/README.md`, `.env.example`, `docs/CHANGELOG.md`.

## 6. Exit criteria

- A run larger than one task's time limit completes; an interrupted run resumes without
  repeating scored items; a cancelled run stops and reports what it did.
- Every result belongs to a pinned dataset version and a recorded fingerprint.
- Every aggregate shows its item count, errored count, and confidence interval.
- Two runs can be compared with a stated significance; gates refuse unusable runs.
- Judge configuration reports agreement with the calibration set, or the run says it is
  unverified.
- Cost and tokens per run are recorded and budgets are enforced.
- No user sees chunk text from a document they cannot open.
- Existing API fields, gate definitions, and CI runners work unchanged; coverage gates hold.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Batched execution writes duplicate results | Unique run item, upsert, atomic claim of items |
| Judge scores are trusted without evidence | Calibration set, agreement reported, heuristic labelled |
| Small datasets give wide intervals | Interval shown; gates require a minimum number of scored items |
| Run cost surprises the organization | Estimate before start, per-run budget, evaluation quota |
| New statuses break existing clients | Only `cancelling` and `cancelled` added; partial results expressed in `outcome` |
| Two runners during the transition | One executor protocol; old path removed on a stated schedule |
| Datasets tuned to the test questions | `dev` and `test` splits; gates read `test` |

## 8. Implementation notes

Decisions of each package, in merge order. Differences between the plan and the code at the time
of writing are listed here so later packages do not rely on stale facts.

### R18-01 - Run data model

Built: migrations `20261216_0001` (tables, columns, constraints, backfill, strict RLS) and
`20261216_0002` (large-table indexes), models `EvaluationRun`, `EvaluationRunItem`,
`EvaluationResult`, enums `EvaluationRunStatus` (adds `cancelling`, `cancelled`),
`EvaluationRunOutcome`, `EvaluationRunTrigger`, `EvaluationRunItemStatus`,
`app/domains/evaluations/fingerprint.py` (typed `RunFingerprint`, canonical hash, field diff) and
`app/domains/evaluations/org_backfill.py` (batched, repeatable backfill).

Plan section 2 checked against the code: facts 3, 4, 5, 6, 7 and 19 still hold (statuses,
`config.metrics_summary`, no tenant column on runs and results). Release 1.7.0 added the
portability registry, which now classifies the new table and columns.

Decisions:

- Two migrations, not one. `evaluation_results` is on the large-table list of the migration
  safety check, and a unique index there must be built `CONCURRENTLY` outside the transaction.
  Doing it in the same revision would leave a half-applied schema after a failure. The first
  revision is transactional and rerun-safe; the second only builds indexes.
- `organization_id` stays nullable on runs and results (NOT NULL is a later contract step).
  Reason: the previous release still inserts rows without it during a rolling deploy, and
  `SET NOT NULL` on the large results table is not allowed by the safety check. Run items
  have it NOT NULL (new table). Every new writer sets it; the repository derives it from the
  dataset or run when a caller does not pass it.
- Strict RLS on all three tables from the first revision (`RLS_STRICT_TABLES_1_8_0`), the
  backfill runs before the policies. Known window: a run or result inserted by the previous
  release without `organization_id` while a tenant is bound is rejected until the rollout
  ends; run the backfill again afterwards (`backfill_organization_ids`).
- Backfill in the migration is batched (5000 rows, only rows still NULL, rows without a parent
  are never selected so the loop ends). Runs are small; results are bounded by past usage.
  The same function can be called later by an operator script if a large install prefers it.
- `summary` is written by `update_evaluation_run_config` whenever the patch carries
  `metrics_summary`, which is the only place the current code writes it. Readers still use
  `config.metrics_summary`; the mirror stays for one release.
- Run items reference questions with `ON DELETE CASCADE`, like results do today. A pinned
  dataset version snapshot (R18-04) is what keeps an old run meaningful, not the question row.
  `question_hash` records what the question said when the run started.
- `fingerprint` is a typed pydantic model (all fields optional, no free text). `config_hash` is
  the SHA-256 of the fingerprint (`RunFingerprint.digest()`), so equal hashes mean comparable
  runs. Filling it from real run data is R18-02 and R18-03; old runs keep an empty fingerprint.
- Counters, totals and judge columns were added to the schema only; their writers come with the
  packages that own them (R18-02 counters, R18-06 judge, R18-08 cost). `idempotency_key` is
  unique per organization (NULLs never collide) and is dropped on export because a client key
  means nothing in the new organization.
- Portability: `evaluation_run_items` is a `tenant` table, runs and results keep their
  parent-path scope with `organization_id` ruled `target_org`, new revisions are registered as
  `no_change` upcasters (all new columns are nullable or defaulted), the schema snapshot
  baseline is unchanged.
- Rollout flag `evaluation_run_engine_v2` is not used by this package: the schema is additive
  and the old path keeps writing runs and results as before (now with the tenant column).
