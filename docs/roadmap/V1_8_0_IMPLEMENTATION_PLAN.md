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

Built: migrations `20261216_0001` (schema only, fully transactional: tables, columns,
constraints, fill triggers) and `20261216_0002` (batched backfill, foreign key validation,
large-table indexes, strict RLS), models `EvaluationRun`, `EvaluationRunItem`,
`EvaluationResult`, enums `EvaluationRunStatus` (adds `cancelling`, `cancelled`),
`EvaluationRunOutcome`, `EvaluationRunTrigger`, `EvaluationRunItemStatus`,
`app/domains/evaluations/fingerprint.py` (typed `RunFingerprint`, canonical hash, field diff),
`app/domains/evaluations/org_backfill.py` and the operator script
`backend/scripts/backfill_evaluation_organization.py` (rerun the backfill; needs the maintenance
role with BYPASSRLS, `DATABASE_MAINTENANCE_URL`, because the strict policy hides rows without
an organization from the application role).

Plan section 2 checked against the code: facts 3, 4, 5, 6, 7 and 19 still hold (statuses,
`config.metrics_summary`, no tenant column on runs and results). Release 1.7.0 added the
portability registry, which now classifies the new table and columns.

Verified on a throwaway postgres:16: upgrade head, downgrade -2, upgrade head, a second
downgrade/upgrade cycle, backfill of seeded legacy rows, and an insert as a NOBYPASSRLS role
with a tenant bound and `organization_id` NULL (filled by the trigger; a row for another
organization is rejected).

Decisions:

- Two migrations. `0001` is schema only and atomic. `0002` commits per backfill batch inside an
  autocommit block (so batching actually releases locks), validates the `NOT VALID` foreign
  keys of the large results table, builds the unique index and organization index
  `CONCURRENTLY`, then creates the strict policies, so nothing is enforced before the data is
  filled. `0002` is rerun-safe; its downgrade drops policies, runs `NO FORCE` and `DISABLE ROW
  LEVEL SECURITY`, and uses `IF EXISTS` so a retry after a partial failure works.
- `organization_id` stays nullable on runs and results (NOT NULL is a later contract step); run
  items have it NOT NULL. Every new writer sets it; the repository derives it when a caller
  does not pass it.
- Transition aid: PostgreSQL `BEFORE INSERT` triggers on `evaluation_runs` (fill from the
  dataset) and `evaluation_results` (fill from the run) set `organization_id` when an insert
  leaves it NULL. The previous release's pods insert without it while a tenant is bound, and
  the strict policy's WITH CHECK would reject those rows; BEFORE ROW triggers run first. Drop
  the triggers and their functions in the contract step that adds NOT NULL.
- The migrations carry their own SQL (no import of application code); `org_backfill.py` exists
  for the operator script and has the same statements.
- All constraint and index names are at most 63 characters (a PostgreSQL limit that
  silently truncated one name and broke a downgrade); a test checks migrations and models.
- Downgrade behaviour: it drops what the migrations added, with one data change: runs in status
  `cancelling` or `cancelled` become `failed`, because the old status CHECK does not allow them.
- `summary` is written by `update_evaluation_run_config` whenever the patch carries
  `metrics_summary`, the only place the current code writes it. Readers still use
  `config.metrics_summary`; the mirror stays for one release.
- Run items reference questions with `ON DELETE CASCADE`, like results do today. A pinned
  dataset version snapshot (R18-04) is what keeps an old run meaningful. `question_hash`
  records what the question said when the run started.
- `fingerprint` is a typed pydantic model (all fields optional, no free text). `config_hash` is
  the SHA-256 of the fingerprint (`RunFingerprint.digest()`). Filling it is R18-02 and R18-03.
- Counters, totals and judge columns are schema only; their writers come with the packages that
  own them. `idempotency_key` is unique per organization and dropped on export.
- Portability: `evaluation_run_items` is a `tenant` table, runs and results keep their
  parent-path scope with `organization_id` ruled `target_org`, new revisions are `no_change`
  upcasters, the schema snapshot baseline is unchanged.
- `backend/app/domains/evaluations/repositories/evaluations.py` is already near 1000 lines.
  Later packages put new repository code (run items, claims, counters) in new modules under
  `app/domains/evaluations/repositories/` and do not extend that file.
- The flag `evaluation_run_engine_v2` is not used here: the schema is additive and the old path
  keeps writing runs and results as before.

### R18-02 - Orchestration

Built: `app/workers/evaluation/engine/` (selection, plan, item, work, finalize, recovery,
entry, stops, errors, notify, dispatch), `app/workers/evaluation/summary.py` (summary assembly
moved out of `run.py`, shared by both engines), repositories
`app/domains/evaluations/repositories/run_items.py` and `run_control.py` (new modules, the
979-line `evaluations.py` is untouched), settings `app/core/settings/evaluation_runs.py`, beat
task `evaluations.runs.recover`. Operator view: `docs/27_INGESTION_AND_WORKERS_RUNBOOK.md`.

Checked against the code: facts 1, 2 and 16 of section 2 still hold; `_clear_stale_results`
stays on the flag-off path unchanged.

Decisions:

- The engine is recorded in `config.run_engine` (`v1` or `v2`), not in a column: the first
  delivery of a queued run decides (flag, then organization override), a run that started
  before the marker existed stays on `v1`. No schema change in this package.
- One delivery is a time slice (`EVALUATION_BATCH_TIME_BUDGET_SECONDS`, default 600 s against
  the 1500 s soft limit) that ends by re-enqueuing `evaluations.run`. Superseded by the
  review follow-up below: the eval index now lives for the whole run (no re-ingest per slice).
- Items are claimed by one conditional `UPDATE ... WHERE status = 'pending' ... RETURNING`
  (`FOR UPDATE SKIP LOCKED` in the sub-select, ignored by SQLite). Superseded by the review
  follow-up below: that form ignored `LIMIT` on PostgreSQL.
- A result and the item status are written in one transaction (finish first; a result is
  written only when the item was still `running`), so no result exists for an item taken away
  from a worker, and a second write for the same item updates the one row.
- Results are now stored for every target (`target_index`), because the summary of a resumed
  run is rebuilt from items and results, not from memory. The existing readers
  (`list_evaluation_results_for_run` and friends) still return every result row, so a
  multi-target run on v2 shows one row per target and question; R18-06 (run detail) filters by
  target. Old runs only have target 0.
- `budget_exceeded` ends as status `failed` with `outcome = budget_exceeded` and
  `error_code = budget_exceeded` (a partial run must not pass a gate); the summary of the
  finished items is still stored. An error rate above the limit ends as `failed` /
  `failed` / `error_rate_exceeded`.
- Pinning: the latest `evaluation_dataset_versions` row becomes `dataset_version_id`; the items
  carry `question_hash`, and an item whose question changed since the plan errors as
  `question_changed` instead of measuring a different question. Snapshot-based question loading
  is R18-04.
- Agent-task datasets stay on the single task path (the per-item contract for them comes with
  the executor interface, R18-03); `chat` pipeline runs work on v2 (same `_compute_question`).
- Error handling: item errors store a code from `engine/errors.py`; the failed result row keeps
  the old `details` shape with `error` set to the code (no exception text). Non-item errors
  (target preparation, database) raise as before; Celery retries the task and the terminal
  failure hook fails a v2 run and skips its pending items.
- Stuck-run recovery uses a maintenance session (cross-tenant read) and then filters every
  write by the run's organization. Items left `running` are released only after the heartbeat
  is stale, because a duplicate delivery may be working on them.
- The concurrent-runs-per-organization check is a soft limit (check, then start), documented in
  the runbook.
- The cost estimate is `{"basis": "item_count", "items": n}` in `config.engine_state.estimate`
  until R18-08; `fingerprint` and `config_hash` are still unset (R18-03).
- Portability: no new table or column. `config.run_engine` and `config.engine_state` live inside
  the existing `evaluation_runs.config` JSON.

Review follow-up (independent review on a real postgres:16):

- Claim: `UPDATE ... WHERE id IN (SELECT ... LIMIT n FOR UPDATE SKIP LOCKED)` claimed every
  pending row on PostgreSQL (30 of 30 with limit 10), because the planner may re-evaluate the
  sub-select. The claim is now two statements in one transaction: select the ids with
  `LIMIT` and `FOR UPDATE SKIP LOCKED`, then update those ids `WHERE status = 'pending'
  RETURNING`. A PostgreSQL-marked test (`requires_postgres`, run by `make test-postgres`) covers
  the limit and parallel disjoint claims.
- Claim token: `attempt` is the token. `finish` and `bump_attempt` require the attempt the
  delivery claimed, so a worker whose claim was released cannot overwrite the new owner. All item
  and result writes (`finish`, `bump_attempt`, `requeue`, result upsert) also filter by
  organization.
- Timestamps: `EvaluationRun.started_at` / `completed_at` (and `EvaluationDatasetVersion
  .published_at`) were mapped as naive `DateTime` while the columns are `timestamptz`; asyncpg
  rejected aware values. Mapping fixed to `DateTime(timezone=True)`, no migration (the columns
  were already timestamptz, checked in `information_schema`). The v1 path
  `update_evaluation_run_status(mark_completed)` was affected by the same bug on PostgreSQL.
- Run lease: stored in `config.engine_state.lease` as `{owner, expires_at}`, taken and renewed by
  compare and set under `SELECT ... FOR UPDATE` on the run row, renewed by a background keeper
  every `lease / 3`; the second delivery returns `busy` without re-enqueue; recovery skips live
  leases. `merge_config` also takes the row lock (no lost keys between the lease keeper and the
  engine). No new column.
- Index lifetime: the eval index is prepared once per target and kept for the whole run
  (`engine_state.targets[key].prepared`); it is removed at finalize, fail, cancel and recovery
  failure. The deadline is checked before preparing the next target.
- Submitter: `user_id` and `request_id` are stored at plan time and reused by every slice and by
  recovery; a chat pipeline run with no user fails `principal_missing` (no elevated fallback).
- Deferred queued runs write the heartbeat (not stale, one chain); runs without a heartbeat in
  `EVALUATION_ACTIVE_RUN_WINDOW_SECONDS` do not count toward the org limit.
- `run_engine` marker is written only for v2. A concurrent plan hits
  `uq_evaluation_run_items_slot` and is treated as planned. The terminal failure hook is guarded
  for v2 runs. Status Literals of the run schemas include `cancelling` and `cancelled`; the
  frontend maps `cancelling` to running.

Second review follow-up:

- The lease is released before the next slice is enqueued (`Lease.release()` stops the keeper
  first, so it cannot take the lease back). A delivery that finds the lease held re-enqueues
  itself with countdown = remaining lease time + 1 (between 1 s and the lease length); a finished
  run is not re-enqueued. The extra chain is bounded (one in, one out) and ends on the terminal
  status. `engine_state.recoveries` is reset by progress (a batch with finished items).
- Claim token on requeue: `requeue(claims=[(item id, attempt)])`; `ClaimedItem.attempt` follows
  the in-process bumps. An item taken by another delivery during a retry raises
  `LeaseLostError`; a lost lease wins over the infrastructure branch of a batch.
- Blocking calls always run in a thread (`offload_blocking=True`); the lease must exceed twice
  `REQUEST_TIMEOUT_SECONDS` (startup validation). A lost lease is checked after corpus
  preparation, and a loser never cleans up the index. The keeper re-raises
  `SoftTimeLimitExceeded` and marks the lease lost. Not done: lease renewal from a thread (a
  blocking stretch longer than the validated bound can still lose the lease; the fencing is the
  claim token and the lease check after preparation).
- Recovery re-reads the run under the row lock before acting; a failed index cleanup is not
  recorded as cleaned (retried); `principal_missing` is decided inside the lease; the terminal
  failure hook skips the unguarded v1 write when the stored engine is v2, also when the guarded
  failure raised.
- Rollout note: a v1 run still `queued` when the flag is switched on starts on v2 (only runs
  already running keep their path).
- The PostgreSQL tests (`requires_postgres`) for these fixes still need a CI run (Docker was
  unavailable here); the SQLite tests cover each scenario with the existing seams.

### R18-03 - Executor interface

Built: `app/domains/evaluations/executors/` (`types`, `base`, `errors`, `registry`,
`legacy_rag`, `chat_pipeline`, `agent_task`), `app/workers/evaluation/runners.py` (thin
facade-reading calls), `app/core/generation_determinism.py`, engine modules `identity`
(fingerprint), `targets`, `agent_summary`, `trials`, `finalize_metrics`; run repository method
`set_identity`. Docs: `12_EVALUATION_AND_MONITORING.md` (Question executors, trials and run
fingerprint).

Checked against the code: releases 1.2.0 and 1.3.0 already have the chat pipeline path
(`pipeline_question.py`) and the agent-task path (`agent_task.py`); both are wrapped, no new
runner was written. Providers have no seed field and temperature is already 0.0 everywhere;
the caches expose `bypass_result_caches`.

Decisions:

- `compute` (raises, no settings) and `execute` (typed result, evaluation settings) per
  executor. The single task engine calls `compute`, so flag-off results are identical; only
  engine v2 pins caches, temperature and seed.
- Error classification moved to the executor package; `engine/errors.py` re-exports it. A
  generic error with a cause is classified by its cause, so `llm_generation_failed` over a
  transient provider error is now retried on v2 (it was permanent before).
- Seed: new optional `ChatCompletionRequest.seed`, taken from the evaluation scope, sent only
  by the OpenAI platform adapter (not local servers or custom base URLs, which may reject
  unknown parameters). Seed is `EVALUATION_SEED + trial` so trials differ only by it.
- `cache_mode: warm` stays an explicit opt-in (R12-11); it is part of the fingerprint's
  retrieval settings hash.
- Executor per run: agent dataset -> `agent_task`, chat principal -> `chat_pipeline`, else
  `legacy_rag`. A re-ingested comparison target keeps `legacy_rag` per item. A config
  `executor` sets the pipeline of a question-answer set; a mismatch with the dataset type
  fails the run as invalid configuration.
- Agent-task datasets on v2: one synthetic target (`agent_task`), no corpus or index. Items
  use `ExecutorFailure` codes (`invalid_agent_task`, `agent_run_failed`); the process-wide
  `agent_runtime_mode` override is applied by the same helper as v1.
- Trials: 0-based `trial` column, items per trial in the plan, `engine_state.trials`, summary
  `run.trials`. Target summaries count items (questions x trials).
- Fingerprint fields still null: `judge_prompt_version` (R18-05), `rag_profile_version`
  (resolved per question inside the chat pipeline). Dataset version is the latest published
  version number until R18-04 pins snapshots.
- Not done: a seed for Gemini and local adapters; API exposure of `trials` and `executor`
  (R18-09). PostgreSQL-only tests were not added (nothing new needs them).

R18-03 review follow-up:

- Chat pipeline errors: the pipeline maps every provider failure to 503, so the executor
  classifies the underlying cause first (a bad key or policy block is permanent) and uses the
  status code only when the cause is unknown. `classify_error` follows the cause chain up to 8
  links and ignores cycles.
- Fingerprint of a `chat_pipeline` run: `answer_model` and `prompt_template_version` are null,
  because the pipeline uses the organization's chat profile and answer template, not the
  evaluation profile and template resolved for the run. The judge model is still recorded.
- The identity (`executor`, `fingerprint`, `config_hash`, pinned dataset version) is written
  only while `config_hash` is empty.
- Invalid configuration: `trials` above 1 with `cache_mode: warm` (later trials would read the
  first answer, so the variance would be zero by construction) and an explicit
  `executor: chat_pipeline` with re-ingested chunking targets (those would run `legacy_rag`).
  `pipeline: chat` without an explicit executor keeps today's per-target fallback.
- Agent-task question scores: an errored task counts 0.0, as on the single task engine.
- Background tasks and context: searched the provider, resilience, cache and worker layers for
  long-lived tasks or threads started lazily. None starts inside an evaluation item: the loop-lag
  monitor starts in the API lifespan, the metrics compactor and metrics server at worker start,
  the Langfuse shutdown thread is a plain thread (threads start with an empty context), the run
  lease keeper starts before any item scope, and the remaining `create_task` and `ensure_future`
  calls are per request and end with it. No change was needed.

### R18-04 - Dataset rules for runs

Built: migration `20261216_0003` (question rule columns, backfill, checks), domain modules
`question_rules.py`, `dataset_io.py` (import/export), `dataset_snapshot.py`,
`services/dataset_health.py` (validation and reference health, shared by the validate endpoint and
the plan step), `app/workers/evaluation/engine/dataset.py` (pinned dataset), quality gate rule
`quality_gates/services/dataset_rules.py`, `GET /evaluation-sets/{id}/export`
(`interfaces/http/evaluation_set_export.py`, helpers in `evaluation_question_fields.py`). Details:
`docs/12_EVALUATION_AND_MONITORING.md` (Dataset rules for runs).

Checked against the code: fact 6 holds (runs read the live questions, no version recorded), and
the version snapshot held only name, description and count, never the questions, so "read
questions from the snapshot" needed the snapshot to be extended first (`snapshot_format` 2;
older versions fall back to the live questions). Fact 12 and 13 hold (single document and page;
`expected_document_id` is `SET NULL`).

Decisions:

- Snapshot: published versions now carry all questions; a run reads them as detached question
  objects (ids kept, so run items still point at question rows). A pinned version whose question
  rows were deleted cannot run (`dataset_snapshot_unavailable`) rather than silently measuring
  fewer questions. Deleting a question while a run is in flight cascades to its items (R18-01's
  choice); the run keeps the rest.
- Pin at plan time, not at creation (the API field and creation-time pin are R18-09). The latest
  published version is chosen once and stored; later deliveries read it.
- Drafts: a never-published set needs `allow_draft` (run config; API field R18-09). "Draft" means
  never published; a published set with unpublished edits runs its latest published version. A
  draft run is marked in `config.dataset_draft` and `run.pinned.draft`, and the gate trigger
  refuses it with 422 (the rest of gate work is R18-07). Runs without the marker (older runs) are
  accepted.
- Splits: `split` is nullable; unset reads as `test` so no existing dataset becomes empty for
  gates. Run config `split` is `test` (default), `dev` or `all`; gates accept only `test` runs.
  The split enters the retrieval settings hash only when not `test` (earlier hashes unchanged).
- Engine v1 (flag off): unchanged (live questions, no drafts, splits or new validation). The only
  shared change is that corpus documents are derived from every expected source, which equals the
  old behavior for datasets that do not use sources. Making v1 pin snapshots would change results
  of runs in flight.
- Tags stay in `metadata.tags` (already in the API and import); no new column.
- Reference memory: `expected_sources` always mirrors the legacy pair on write (and is backfilled
  by the migration), so the document id outlives `SET NULL`. Re-versioning is detected only when a
  reference carries `document_version_id`; the API records the current version when it writes the
  reference. Older references have none and can be flagged only as missing, not stale.
- `reference_missing` is an item outcome: status `skipped`, `error_code = reference_missing`, no
  result row, not counted as error or done. It is decided at plan time (stored in
  `engine_state.pinned.reference_missing`) so every item of a run agrees. All questions missing:
  the run fails with that code.
- Plan-time failures use safe codes: `dataset_not_published`, `dataset_snapshot_unavailable`,
  `dataset_empty`, `dataset_duplicate_questions`, `dataset_inaccessible_documents`,
  `dataset_invalid_language`, `dataset_invalid_rules`. The failing run has no items.
- "Inaccessible for the launching user": the policy engine is evaluated for the launching user
  (chat pipeline principal, else the resolved administrator). If the user is no longer an
  administrator the single-task path has no principal and only the organization check applies
  (fail closed would break runs started by service accounts).
- Scoring: the metrics still read the single document and page; required facts, forbidden
  content, weights, multi-source recall and the behavior-aware refusal score belong to R18-05.
  The helpers (`effective_behavior`, `effective_weight`, `effective_sources`) are ready for it.
- Portability: `expected_sources` and `evaluation_dataset_versions.snapshot` use `json_refs` so
  document and question ids follow the remap; `required_facts` and `forbidden_content` are
  reviewed JSON; `20261216_0003` is a `no_change` upcaster. The older workspace export carries
  the rule fields but no document references.
- Import: a CSV list cell is a JSON array or `|` separated; a row naming a document the
  organization does not have is a per-row error (not a 404 for the batch). The export endpoint is
  new (there was none for datasets).
- Review fixes: expected source document version and chunk ids follow the portability remap;
  a launcher who lost the role fails the run (`launcher_not_allowed`); a run planned without a
  version stays on live questions; migration DDL commits before a set-based, batched backfill
  (autocommit); CSV export escapes formula cells; import uses the access policy and records
  versions; legacy edits rewrite only the first source; snapshots are capped
  (`EVALUATION_MAX_SNAPSHOT_QUESTIONS`); one version is loaded, not all.
- Not done: PostgreSQL run of migration 20261216_0003 (Docker unavailable; SQLite upgrade,
  downgrade, backfill and checks are tested); the dataset builder UI for the new fields (R18-10);
  the creation-time pin and `allow_draft` API field (R18-09); `items_done` does not count
  `reference_missing` items (they are `skipped`).

### R18-05 - Metrics and statistics

Built: package `app/domains/evaluations/metrics/` (pure, no I/O: `retrieval`, `answer`,
`refusal`, `operations`, `item`, `bootstrap`, `aggregate`, `ops_report`, `report`), worker glue
`app/workers/evaluation/engine/metric_report.py`, hooks in `engine/item.py` (record per scored
item) and `engine/finalize.py` (report per target), settings in
`app/core/settings/evaluation_runs.py`. Details: `docs/12_EVALUATION_AND_MONITORING.md`
(Metrics and statistics).

Checked against the code: the question has a `difficulty` field (so that breakdown exists);
tags live in `metadata.tags`; the stored item details hold chunk snippets (400 characters), not
full chunk text, and no answer text (the answer is in the result row).

Decisions:

- The record per item is computed when the item is scored (the answer and the question rules are
  at hand) and stored as `details.metrics_v2`; the summary is built from stored items only, so
  it is identical after a resume. Engine v1 does not write records or the report (v1 summary
  unchanged, as preferred).
- New data lives under one new key, `metric_report`, in each target summary and (first target)
  at the top of the run summary. No existing key changed. The old `refusal_accuracy` keeps its
  meaning; the new refusal block uses `expected_behavior`.
- Resampling unit is the question (trials averaged first); per-metric seeds derive from the fixed
  base seed plus the metric key, so results do not depend on computation order.
- Weights: the question `weight` applies to quality metrics and refusal counts; operations are
  unweighted (they describe the system). The weighting is recorded in `statistics.weighting`.
- Faithfulness is a sentence-overlap heuristic over the stored chunk snippets (a lower bound);
  the old heuristic score (`faithfulness_score`) stays as it was. R18-06 adds judge values next
  to these, labelled `judge`.
- Percentiles carry no interval (cost of resampling a percentile over thousands of items).
- Errored items are not scored and not zero-filled; each block carries the errored and skipped
  counts instead. An errors-as-zero variant is not provided.
- Not done: reading the report in the API schemas and frontend (R18-09, R18-10); the judge
  label values; PostgreSQL-specific tests (nothing new needs them).

R18-05 review follow-up:

- Performance: one resample index list per scope shared by all metrics (`bootstrap_many`, column
  sums at C speed), breakdown groups use `EVALUATION_BOOTSTRAP_GROUP_RESAMPLES` (200), a work cap
  `EVALUATION_BOOTSTRAP_MAX_WORK` (questions x resamples) skips intervals with the reason
  `work_cap`, `EVALUATION_BOOTSTRAP_RESAMPLES` is at most 5000, and the report is computed in a
  thread at finalize so the lease keeper keeps renewing. 5000 questions: about 5.5 s CPU per
  target (it was 76 s).
- The run list and the finalize task result and audit log omit `metric_report`; the run detail
  keeps it.
- Chunk-id matching only on the stored index; evaluation-index targets match by document and
  page. `relevance` is null (`unavailable`) until the judge. nDCG ideal counts only sources not
  implied by a more specific one. P@k divides by k; MRR is MRR@k. Faithfulness drops stopwords
  and is null for unsegmented (CJK) text, with a note. Forbidden content matches whole words.
  Refusal blocks report their real denominators; operations are resampled by item; intervals
  record `valid_share`, and a metric with fewer than two questions gets no interval.

### R18-06 - Judge

Built: migration `20261216_0004` (`evaluation_judge_cache`, `evaluation_calibration_examples`,
`evaluation_judge_calibrations`, `evaluation_item_reviews`, all strict RLS), models
`app/models/evaluation_judge.py`, package `app/domains/evaluations/judge/` (rubrics, config,
service, agreement), repository `repositories/judge.py`, services `calibration.py`,
`calibration_requests.py`, `item_review.py`, engine modules `judging.py`, `judge_summary.py`,
`retention.py`, task type `evaluation_judge`, task `evaluations.judge.calibrate`. Details:
`docs/12_EVALUATION_AND_MONITORING.md` (Judge).

Decisions:

- The rubric judge runs on engine v2 only. The executor runs with its inline judge off and the
  item is judged afterwards; engine v1 and `workers/evaluation/judge.py` are unchanged.
- One call per metric and item (faithfulness, correctness, relevance). A combined call would
  cost fewer tokens but would tie the cache and the retry of one metric to the others.
  Correctness is opt-in (`metric_options.correctness`) and needs required facts or an expected
  answer. Refusals are not judged.
- Flat `faithfulness_score` and `answer_relevance_score` of a judged item hold the judged value,
  or null when the judge failed (never a heuristic in its place). Heuristic values are kept in
  `details.heuristic_scores`, `details.score_source` says which is which, and the metric report
  has separate `judge` and `answer` families. Refused items keep the heuristic flat value, as
  before.
- Judge profile: organization `evaluation_judge` profile, else `EVALUATION_JUDGE_PROVIDER` and
  `EVALUATION_JUDGE_MODEL`, else the run's evaluation profile. The organization's provider
  policy is checked first. The config is stored in `engine_state.judge` at plan time.
- A run's `metric_options.judge_model_name` comes before the judge profile (evaluation
  profile's provider, provider policy checked).
- Cache key: organization, rubric version, prompt version, provider, model, reply budget, question, answer,
  expected answer, required facts and, for faithfulness only, the passages. Cache rows and the
  item's usage events are written in the transaction that finishes the item.
- Overrides live in `evaluation_item_reviews` (one per item and metric, with the judge score at
  the time). `summary.reviewed_metrics` is the aggregate with overrides
  (`method: judge_with_review`); the other keys and the quality gates stay unreviewed.
- Calibration runs as a Celery task, counts one against the evaluation quota, and is reported
  per judge configuration digest (`stale` when the labels changed since). A metric is
  calibrated only with `EVALUATION_JUDGE_MIN_CALIBRATION_EXAMPLES` labels and few judge errors;
  gates read this at gate time. A run with its own judge model has its own digest, so
  `judge_agreement_min` refuses it unless that configuration was calibrated.
- For R18-09: `record_review`, `calibration.add_example` / `list_examples` /
  `delete_example` / `calibration_status` and `request_calibration` are the service calls behind
  the routes. Judge rationales and claims can quote document text: run detail and item routes
  must apply D21 to `details.judge` as they do to chunk snippets.
- Portability: examples and reviews are exported; cache and calibrations are skipped (derived).

### R18-07 - Comparison, baselines, and gates

Built: package `app/domains/evaluations/comparison/` (paired statistics, report), repository
`repositories/comparison.py`, service `services/run_comparison.py`, migration `20261216_0005`
(`evaluation_reference_runs`, strict RLS), the finalize hook that stores
`summary.reference_comparison`, gate thresholds `max_error_rate`, `min_scored_items`,
`judge_agreement_min` and their refusals in `quality_gates/services/dataset_rules.py`.

Decisions:

- Pairs are questions with the same `question_hash`, scored in both runs, trials averaged.
  Runs with different pinned dataset versions are reported as not comparable and no regression
  is flagged. Runs of different datasets, and runs without item records (engine v1), are
  refused; F148 comparison still serves those.
- Test: paired sign-flip permutation (exact up to 12 non-zero differences, seeded Monte Carlo
  up to 1000, normal approximation above), standard library only. Regression = interval of the
  weighted mean difference excludes zero, p is below one minus the confidence level, and the
  drop exceeds `EVALUATION_REGRESSION_TOLERANCE`; below `EVALUATION_REGRESSION_MIN_PAIRS`
  pairs the block says `insufficient_data`. No multiple-comparison correction. `judge.*` is
  not flagged when the judge (provider, model, prompt, rubrics, limits) differs. Only
  completed runs store a reference comparison.
- Latency, tokens and cost are not part of the paired test; they stay in the run summaries.
- A question passes when it was refused exactly when expected, has no forbidden content, and
  its correctness (judge, else heuristic, else retrieval hit rate; the first signal both sides
  have, the judge only when it is the same judge) is at least 0.5.
- A new table instead of a column on `evaluation_sets` avoids a circular foreign key.
- Gate refusals are `422`, like the draft refusal. A run that did not complete or has no
  summary is refused for engine v2 (and for older runs when the gate sets a limit). A gate on a
  judged metric applies the error rate and minimum count to the judged items. For engine v2 runs an unfinished outcome,
  an error rate above `EVALUATION_GATE_MAX_ERROR_RATE` and fewer than
  `EVALUATION_GATE_MIN_SCORED_ITEMS` scored items are refused; older runs only when the gate
  sets the limit. `regression_delta_max` uses the paired result for two engine v2 runs of one
  dataset version (hit rate, faithfulness, relevance, refusal accuracy, language); with too few
  pairs, a different judge, other metrics or other runs it compares means as before.
- For R18-09: `compare_runs`, `changed_items` (keyset by question id) and `pin_reference_run`
  are the service calls; `ComparisonNotFoundError` maps to `404`, `ComparisonInvalidError` to
  `409` or `422`. `changed_items` returns question text and both answers.

### R18-08 - Cost, usage, tracing, metrics, and alerts

Built: `services/run_estimate.py`, `app/core/metrics_evaluation.py`, the alert rules
`rules/evaluation.yml` with promtool tests, one `evaluation.item` span per item, the per-run
cost limit `max_cost_usd` in the stored run config. Usage events per model call and the trace
linkage came with R18-06. No migration, no new setting.

Decisions:

- Usage: the calls of an item are booked in the transaction that finishes it, so a redelivery
  books nothing twice. The calls of an attempt whose worker died before that are not booked.
  The chat pipeline keeps booking its own `evaluation.chat_completion` events.
- Estimate: `history` scales the per-item tokens and the 10th and 90th cost percentile of up
  to 200 results of the dataset's last 5 runs; `heuristic` uses assumed sizes (in the module,
  not measured) with a range of half to double. Embedding cost is not included in the
  heuristic. It is stored in `engine_state.estimate` and in `summary.run.estimate`.
- `max_cost_usd` only lowers `EVALUATION_MAX_RUN_COST_USD`. It is checked before each item, so
  a run can pass it by the items already in flight. A model without a price (no catalogue or
  profile-independent rate) is estimated as `cost_usd: null` with `unpriced: true`, and
  `max_cost_usd` is refused (`cost_limit_unpriced_model`) unless
  `EVALUATION_MAX_RUN_TOKENS` is set.
- Metrics carry no organization, user or run labels. Items skipped in bulk after a stop are
  not counted in `rudix_evaluation_items_total`.
- For R18-09: `estimate_run(...)` serves `dry_run`; the route adds `max_cost_usd` (greater
  than 0) to the request schema, the worker already reads it.

### R18-09 - API

- Routes of the plan's table, plus `GET /evaluations/runs/{id}/comparison` and
  `/comparison/items`, `GET /evaluation-sets/{id}/reference-run`, and
  `/evaluations/calibration` (status, examples, run). Shapes: `schemas/run_api.py`.
- Permissions: view is every role (and tokens with `evaluations_view`), run is owner/admin and
  `evaluations:run` tokens, review (override, calibration, reference pin) is owner/admin
  humans only. Another organization's id is `404`.
- D21 (`services/source_access.py`): checked against the caller's current access, one batched
  lookup per page. A result citing a document the caller cannot open (or a deleted one) has
  no answer, no snippets, no judge rationale or claims, and `answer_restricted = true`.
  Answers without recorded sources are visible to owner and admin only (fail closed). It
  applies to run detail, items, comparison, export and `/compare`. Calibration examples are
  free text with no recorded source, so D21 cannot filter them; only owner and admin users
  see them.
- `Idempotency-Key`: the key is a column of the run, the request hash is in its config. Same
  body returns the same run (`replayed = true`), another body is `409
  idempotency_key_reused`. `dry_run` answers `200` with `RunDryRunResponse`.
- Options that only the v2 engine can honour are `422 requires_run_engine_v2` when the flag
  is off. The engine is stamped on the run at creation.
- Cancel of a v1 run is `409` unless it is still queued and v2 is on. Retry resets errored
  items, counts one quota run and replaces the run's totals. Rerun links `parent_run_id` and
  keeps the pinned dataset version.
- Export streams result rows in keyset batches of 200 with CSV formula escaping and an audit
  entry. Items skipped without a result are not rows.
- Realtime event `evaluation.run` (`run_id`, `status`, `items_done`, `items_total`), throttled
  per run by `EVALUATION_PROGRESS_EVENT_INTERVAL_SECONDS` (default 2).
- CI runners read `outcome` and fall back to `status`.

### R18-11 - Scheduled runs (D22)

- Table `evaluation_schedules` (migration `20261216_0006`, strict RLS, not exported by the
  organization export). Off by default: `FEATURE_ENABLE_EVALUATION_SCHEDULES` and the F159
  flag `evaluation_schedules`.
- Routes `/evaluations/schedules` (list, get: view; create, change, delete: owner and admin
  users). Any change makes the caller the owner, so nobody can widen a run that uses another
  person's permissions. Disabling and deleting work with the flag off.
- Cron: five fields parsed by Celery's `crontab` in an IANA time zone, stored as UTC. A
  restricted day of month and day of week must both match. A skipped wall time is skipped, a
  repeated one fires once. Ticks must be `EVALUATION_SCHEDULE_MIN_INTERVAL_MINUTES` (60)
  apart; at most `EVALUATION_MAX_SCHEDULES_PER_ORG` (20) per organization.
- Beat task `evaluations.schedules.run_due` (every 60 s, 50 schedules per poll). A tick is
  claimed by a conditional update of `next_run_at`, committed with the run; missed ticks
  collapse into one. A crash before the commit repeats the tick at the next poll.
- The run goes through the API workflow as the owner with their current role and document
  access, `triggered_by = schedule`, same quota. Owner gone or demoted, lost documents or an
  invalid configuration disable the schedule with `disabled_reason`; quota, a still active
  previous run or a broker failure skip the tick (`last_error_code`).
- After a scheduled run ends, the owner gets an in-app notification when it failed, or when a
  metric regressed against the pinned reference run (metric count only, no text).

### R18-10 - Frontend

Built: typed client `frontend/src/lib/api/evaluation-runs.ts`, pages under
`src/components/evaluations/run-center/` (runs and start dialog, run page, items, comparison,
calibration, schedules), realtime event `evaluation.run` with polling as fallback, and server
run history on the datasets page.

Decisions: run history comes from the server only. The browser-storage history of earlier
releases was shared by every user of a browser, so it is no longer written and its key is
removed. Runs of the single task engine show the earlier detail view. The pages are plain (theme colours
only) so the later UI redesign restyles them in `ui.tsx`. The only navigation change is one
link on the datasets page. The schedule form sets name, dataset, cron and time zone; run
options of a schedule are set through the API.

### R18-12 - Tests, documentation, rollout

Built: `test_evaluation_end_to_end_r18_12.py` (recorded replies, connections refused),
`e2e/evaluation-runs.spec.ts` (start, progress, results, cancel, compare against a mocked
API) and the scale baseline (`docs/12`). The run engine tests no longer let rerank or judge
reach a real provider. `evaluation_run_engine_v2` and `evaluation_schedules` stay off.
