# Automations Technical Design

- Owner: platform
- Status: **Backend of the first release built** (AU-00 to AU-09, AU-11, AU-12), flag `automations` off. Pages (AU-10), pilot (AU-13), and later releases are not. T1 to T9 are the design; where the code differs, T10 and T11 are right.
- Last Updated: 2026-12-27
- Code facts read on: `develop` at `807f968f`
- Related docs: [AGENT_AUTOMATIONS_PLAN.md](./AGENT_AUTOMATIONS_PLAN.md) (read first), [07_API_DESIGN.md](../07_API_DESIGN.md), [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md)

Scope: how the engine, data, and API of automations are built. Assumption: PostgreSQL, Celery with
beat, Redis, and the outbox as they run today. No new service, container, queue technology, or
library.

Contents: [T1 Modules](#t1-modules) · [T2 Time](#t2-time-rules) · [T3 Run flow](#t3-run-flow) · [T4 Change list](#t4-change-list) · [T5 Recipes](#t5-recipes-and-the-chat-transport) · [T6 Data model](#t6-data-model) · [T7 API](#t7-api) · [T8 Settings](#t8-settings-and-operation) · [T9 Failures](#t9-failure-modes) · [T10 API for the pages](#t10-api-for-the-pages) · [T11 Built differently](#t11-built-differently)

## T1 Modules

| Place | Content |
|---|---|
| `backend/app/shared/scheduling/` | Time rules moved from evaluations |
| `backend/app/domains/automations/` | `schemas/`, `repositories/`, `services/` (change list, fingerprint, budget, read check) |
| `backend/app/domains/automations/recipes/` | One file per recipe and a registry |
| `backend/app/application/automations/` | Create, preview, claim, execute, deliver, pause |
| `backend/app/application/chat/transports/automation.py` | Chat pipeline without a session |
| `backend/app/interfaces/http/automations.py`, `admin_automations.py` | Routes |
| `backend/app/workers/automation_tasks.py` | Celery tasks |
| `backend/app/models/automation.py` | Tables |
| `frontend/src/components/automations/`, `frontend/src/lib/api/automations.ts` | Pages and client |

Shared with evaluation schedules: the time rules, the claim method, and the organization limit
under a lock. Not shared: the table and the runner. An evaluation schedule needs a test set, a
snapshot of settings, and a regression check; joining both would make each harder to change.

## T2 Time rules

Today `backend/app/domains/evaluations/services/schedule_times.py` reads five cron fields and an
IANA time zone and returns the next time in UTC. It moves to `app/shared/scheduling/` with a
re-export at the old path.

| Case | Rule for automations |
|---|---|
| User choice | Daily, weekdays, weekly, monthly, once a day when something changes. Stored as cron; the user never sees it |
| Time zone | From the profile; stored with the automation. Changing the profile asks once whether to move them |
| Skipped hour (clock forward) | Runs at the first valid minute after the gap, as cron does [S4 in the plan]. Evaluation schedules skip that day today and keep doing so; the module gets an option `gap="skip"` or `"after"` |
| Repeated hour (clock back) | Runs once, at the first occurrence |
| Monthly on day 29 to 31 | The interface offers "first Monday" and "last day". Raw cron cannot say this, so the rule is a small typed value next to the cron text |
| Shortest interval | 60 minutes, as evaluation schedules |
| Spread | Many choose Monday 08:00. Start is delayed by a fixed 0 to 10 minutes, taken from a hash of the automation ID, so it is the same every week. The page shows 08:00 |

## T3 Run flow

### Triggers

| Trigger | How it sets `next_run_at` |
|---|---|
| Schedule | Next time by T2 |
| Event | Idle automations hold the next safety check, once a day. An event moves the time forward to now + 10 minutes, never closer to the last run than the chosen limit ("once a day") |
| Run now | A run row is created directly with the reason `manual`; `next_run_at` does not change |

**Events.** When a document becomes `indexed` (`backend/app/workers/ingestion/stages/finalize.py`),
is deleted, or a sync run ends (`backend/app/domains/connectors/services/sync/writer.py`), the same
transaction adds an outbox row `automations.wake`. Key: `automations:wake:{organization}:{5-minute
bucket}`. An existing key is a no-op, so a sync of 5,000 files adds a few rows. `available_at` is
the end of the bucket. A transaction that commits after its bucket was sent is found by the next
wake or the daily check. The payload has IDs only. If the
flag is off for the organization, no row is written.

The wake task moves matching automations in one `UPDATE`.

### Claim and execute

```text
automations.poll        every 60 s, beat
  1. switches on? else stop
  2. due rows, fair order, FOR UPDATE SKIP LOCKED, at most 50
  3. per row, one transaction:
       move next_run_at (only if unchanged)      <- claim
       insert automation_runs (automation, tick)  <- unique
       outbox: automations.run.execute
automations.run.execute(run_id)
  1. take lease (only from queued, or expired lease)
  2. owner active, member, permitted? else pause
  3. change list and fingerprint; same? -> finished, "nothing_new"
  4. reserve budget; none -> "skipped", budget_reached
  5. recipe: gather -> think -> check (lease renewed between steps)
  6. permissions and switches again
  7. one transaction: result, memory, cost, run finished, outbox delivery
automations.deliver(result_id, recipient)   notice, email link
automations.reap        every 60 s: expired leases -> queued again or failed
automations.maintain    daily: retention, safety check, budget messages
```

**Rules**

- *Once per tick.* Unique `(automation_id, tick_key)`. A second message for the same run finds a
  lease or a final state and ends.
- *A crash before step 7 saves nothing.* The retry starts at step 1 and may call a model again;
  both calls count against the budget. Step 7 checks that the lease is still its own, so a slow
  old worker cannot write over a new one.
- *No overlap.* If a run is active when the next tick comes, the tick is recorded as `skipped`,
  `previous_active`.
- *Retries.* Temporary errors: up to three tries, after 5, 15, and 45 minutes, plus a random part.
  Permission, validation, and budget errors are not retried.
- *Downtime.* Several missed ticks become one run. If the latest missed tick is older than half
  the interval, or 24 hours at most, it is skipped and the next normal time counts. **Dates coming
  up** and **Source problems** always run, because they show the present state.
- *Pause.* Three failed runs in a row, owner or access lost, source removed. The reason is a code.
- *Clock.* All comparisons use database time.

**Fairness and limits.** The due list is ordered by `row_number()` per organization, then by time,
so each organization gets its first run before any gets its second. At most two runs per
organization and one per person at a time, counted from live leases. Runs use the existing default
worker pool (`backend/app/workers/pools.py`) through the setting `CELERY_QUEUE_AUTOMATIONS`, so an
operator can move them later. Chat does not wait for them: it runs in the API process.

## T4 Change list

A time stamp alone is not enough: transactions can commit out of order, access can change without
a document change, and clocks differ. Each automation that reports changes therefore keeps a small
memory of the documents it has seen.

```text
now     = documents in the chosen place, indexed, readable by the owner
          -> (document_id, change marker)
before  = automation_seen_documents of the last successful run

new      in now, not in before, and first indexed after the last run
gained   in now, not in before, but older       -> "New for you"
changed  in both, marker differs
gone     in before, not in now                  -> only a count, no titles
```

- The change marker comes from the text version: checksum of the current version and index version.
  A new title, tag, or reindex with the same text is not a change.
- The first run saves the memory and reports the last seven days by indexed time.
- Memory is replaced in the same transaction as the result. A failed run changes nothing, so
  nothing is lost.
- Permission filter: `document_access.py`, in batches, in the query where possible. The list of
  readable documents is made before any title is loaded.
- Large places: above `AUTOMATION_MAX_SEEN_DOCUMENTS` (proposed 20,000) the run uses the indexed
  time with an overlap of one hour and a check against the last result. The page then says
  "Removed documents are not counted for this many files".
- A1 uses the fingerprint only, not this memory. `compute_permission_fingerprint` returns nothing
  above its document limit; then A1 runs normally and compares the found passages with last time.

**Needed first (AU-01).** Ingestion writes the indexed time of the version in the commit that sets
`indexed`; a connector content update creates a version if the checksum differs; an index on
`document_versions (organization_id, indexed_at)`. All three are safe to repeat.

## T5 Recipes and the chat transport

```python
@dataclass(frozen=True)
class Recipe:
    key: str                        # "weekly_changes"
    version: int                    # part of the fingerprint
    settings_model: type[BaseModel] # typed, extra fields refused
    triggers: frozenset[Trigger]
    allowed_roles: frozenset[str] | None
    cost_class: CostClass
    max_model_calls: int
    gather: GatherStep              # database and search only
    think: ThinkStep | None         # none for cost class "none"
    check: CheckStep                # citations, shape, limits
```

- A recipe gets a run context with principal, place, budget, and clock. It has no database session
  of its own and no way to send messages. A test fails if a recipe imports an email, webhook, or
  bot sender.
- Recipes are found by a registry in code, as tools are today. Adding one needs a review, tests,
  and texts in six languages.
- Recipe changes raise `version`. An automation stays on its settings; if a new version needs
  other settings, a function converts them. If that is not possible it pauses and asks.

**Transport `automation`**, modelled on `transports/evaluation.py`:

| Topic | Rule |
|---|---|
| Session | None. Result goes to the recipe, not to `chat_messages` |
| Quota | `automation_runs`, not `questions` |
| Answer settings | Current organization settings, as in chat |
| Cache | Permission-aware answer cache allowed; the result keeps its time |
| Usage | One event per call with area `automation`, automation and run ID |
| Policies | All policy, injection, and verification stages stay on |
| Restricted place | `document_ids` holds at most 50. A3 and A8 search with a filter on changed documents in batches, inside the retrieval service, not by raising that limit for the public API |

**Reading the user's sentence.** Two steps. First a word check in the six languages ("every",
"weekly", "tell me when") without a model. Only on a hit, one utility model call returns recipe
key, settings, time, and confidence in a fixed shape. The server checks it: unknown recipe becomes
A1, unknown source becomes "All my sources" with a note, too short interval becomes one hour. The
input is the typed sentence, plus names of sources the person can see.

## T6 Data model

All tables have `id`, `organization_id` (cascade), `created_at`, `updated_at`, strict row security
(new list in `backend/app/db/rls.py`, then `backend/scripts/render_force_rls_sql.py`), and an entry
in the portability registry. Times are UTC.

**`automations`**

| Column | Notes |
|---|---|
| `owner_id` | user, set null; null only while paused |
| `name` | up to 120 characters |
| `recipe_key`, `recipe_version` | checked against the registry in code, not by a database check |
| `settings` | JSON, checked by the recipe model; IDs of sources, no names |
| `trigger_type` | check: `schedule`, `event`, `manual` |
| `cron`, `calendar_rule`, `timezone` | null for `manual` |
| `status` | check: `active`, `paused` |
| `pause_reason` | code; check: set only when paused |
| `next_run_at` | check: null when paused or manual |
| `last_run_at`, `last_result_id`, `failure_count` | shown in the list |
| `email_enabled`, `notify_when_empty`, `answer_language`, `ends_at`, `max_cost_usd` | Advanced |
| `revision` | counts edits; a stale edit gets 409 |

Indexes: `(next_run_at) where status = 'active'`; `(organization_id, owner_id, status)`.
Versions of definitions are not a table of their own: each run stores `settings_snapshot` and
`revision`, and the audit log says who changed what. That answers "why did it do this" with less.

**`automation_runs`**

| Column | Notes |
|---|---|
| `automation_id` | cascade |
| `tick_key` | planned time, or `manual:{idempotency key}`; unique with `automation_id` |
| `status` | check: `queued`, `running`, `finished`, `skipped`, `failed`, `cancelled` |
| `outcome_code` | `news`, `nothing_new`, `budget_reached`, `previous_active`, `owner_not_allowed`, ... |
| `planned_for`, `started_at`, `finished_at`, `attempt`, `retry_at` | |
| `lease_owner`, `lease_expires_at` | as `agent_runs` |
| `settings_snapshot`, `revision`, `recipe_version`, `fingerprint` | |
| `documents_checked`, `documents_changed`, `model_calls`, `input_tokens`, `output_tokens`, `cost_usd`, `cost_reserved_usd` | numbers only |
| `step_log` | JSON, at most 20 entries: step, duration, count, code. No text |

Indexes: `(automation_id, planned_for desc)`; `(organization_id, status)`; `(lease_expires_at)
where status = 'running'`. Steps are not a table: recipes have three, and nobody edits them.

**`automation_results`**

| Column | Notes |
|---|---|
| `automation_id`, `run_id` | cascade; `run_id` unique |
| `kind` | check: `news`, `preview` |
| `summary_counts` | JSON numbers, used for list and notice |
| `expires_at` | retention; previews 24 hours |

**`automation_result_parts`**

| Column | Notes |
|---|---|
| `result_id`, `position` | cascade, unique together |
| `type` | check: `text`, `list`, `table`, `pairs`, `figures` |
| `content` | JSON with text and citations; size limit 64 KB |

**`automation_result_sources`**: `part_id` (cascade), `document_id` (cascade), `cited` (yes or no);
unique `(part_id, document_id)`, index `(document_id)`. Every document given to the model for the
part is listed. Deleting a document deletes its parts in the same transaction, before the row
goes, through the document deletion service. Lists and tables use one part per row group, so one
hidden document does not hide a whole table.

**`automation_recipients`** (R2): `automation_id`, `user_id`, `added_by`; unique pair. Removing a
member removes the row.

**`automation_result_reads`**: `result_id`, `user_id`, `opened_at`, `rating`, `rating_reason`;
unique pair.

**`automation_seen_documents`**: `automation_id`, `document_id`, `marker`; primary key on both.

**`automation_org_settings`**: `organization_id` unique, `enabled`, `monthly_budget_usd`,
`email_allowed`, `warned_month`.

Also changed: allowed values for notice type (`automation_result`, `automation_paused`), email type
(`automation_result`), AI Protect surface (`automation`), quota type (`automation_runs`).

| Topic | Rule |
|---|---|
| Retention | Results 90 days, runs 180 days, previews 24 hours; the newest result is kept while the automation exists. New daily task; on by default, because these tables hold content |
| Delete automation | All rows of it, at once |
| Delete account | Its automations and results are deleted, or taken over before that |
| Delete organization | Cascade |
| Export | `automations` as settings, `status` always `paused` with `imported`; all other tables `Policy.SKIP` with a reason. Default of D10 |
| Row security | Organization only. Owner and reader checks are in the services, as for documents |

## T7 API

Prefix as other routes. Session sign-in only, flag `automations`, permission to use chat. An
automation of somebody else returns 404. Errors use the existing shape
`{"error": {"code", "message", "request_id", "details"}}`.

| Method and path | Purpose |
|---|---|
| `GET /automations/gallery` | Recipes this person can use, with default settings |
| `POST /automations/draft` | Sentence or chat turn to a filled card; saves nothing |
| `POST /automations/preview` | Real result, not turned on; 202 with a run ID |
| `GET /automations/runs/{id}` | State of a preview or a manual run |
| `POST /automations` | Save and turn on |
| `GET /automations` | Own automations, by page |
| `GET`, `PATCH`, `DELETE /automations/{id}` | Read, edit, delete |
| `POST /automations/{id}/run`, `/pause`, `/resume` | Actions |
| `GET /automations/results` | Inbox, by page, filter `unread`, `automation_id` |
| `GET /automations/results/{id}` | Parts the reader may see |
| `PUT /automations/results/{id}/read`, `/rating` | Opened, useful or not |
| `POST /automations/results/{id}/follow-up` | New chat session for the reader; returns its ID |
| `GET /admin/automations`, `GET` and `PUT /admin/automations/settings` | List without content, budget, switch |
| `POST /admin/automations/{id}/pause`, `/take-over` | Admin actions |

**Draft**

```json
POST /automations/draft
{ "text": "Tell me when a document about Acme changes", "chat_message_id": null }

200
{ "matched": true,
  "draft": {
    "recipe_key": "topic_watch",
    "name": "About Acme",
    "settings": { "topic": "Acme", "scope": { "mode": "all" } },
    "schedule": { "kind": "on_change", "at_most": "daily", "timezone": "Europe/Berlin" } },
  "notes": [] }
```

`matched: false` means: treat it as a normal question. Wrong or unreadable input is 422.

**Create.** Needs the header `Idempotency-Key`. The same key and body returns the first answer; the
same key with another body returns 409.

```json
POST /automations
{ "recipe_key": "weekly_changes", "name": "What changed this week",
  "settings": { "scope": { "mode": "all" } },
  "schedule": { "kind": "weekly", "weekday": "monday", "time": "08:00",
                "timezone": "Europe/Berlin" },
  "options": { "email": false, "notify_when_empty": false },
  "preview_run_id": "5b0c..." }

201
{ "id": "9f1e...", "status": "active", "revision": 1,
  "next_run_at": "2027-01-04T07:00:00Z",
  "limits": { "active": 3, "maximum": 10 } }
```

If the preview fits the settings, it becomes the first result. `PATCH` needs `revision`.

**Result**

```json
GET /automations/results/{id}
200
{ "id": "...", "automation": { "id": "...", "name": "What changed this week" },
  "created_at": "2026-12-28T07:03:00Z", "late": false,
  "checked": { "documents": 214, "changed": 3 },
  "parts": [
    { "type": "text", "text": "The travel policy now needs approval above 500 EUR. [1]",
      "citations": [ { "index": 1, "document_id": "...", "chunk_id": "...", "page": 3 } ] },
    { "type": "hidden" } ],
  "can": { "rate": true, "follow_up": true, "edit": true } }
```

| Status | Code | When |
|---|---|---|
| 403 | `automations_disabled` | Turned off by an admin |
| 403 | `recipe_not_allowed` | Role does not fit |
| 404 | `automation_not_found` | Missing, or not visible to this person |
| 409 | `automation_limit_reached` | With `limit` and `scope` (person or organization) |
| 409 | `revision_conflict` | Edited somewhere else |
| 409 | `run_active` | Run now while a run is active; returns its ID |
| 422 | `settings_invalid`, `interval_too_short`, `scope_empty` | With the field name |
| 429 | `rate_limited`, `budget_reached` | With the time to try again |

Realtime: a new event `automation.result` with `automation_id`, `result_id`, and status, sent only
to its readers, in `backend/app/domains/realtime/events.py`. The page then loads by the API.

## T8 Settings and operation

| Setting | Proposed default |
|---|---|
| `FEATURE_ENABLE_AUTOMATIONS` | false |
| `AUTOMATIONS_PAUSED` | false |
| `AUTOMATIONS_DISABLED_RECIPES` | empty |
| `AUTOMATION_POLL_SECONDS`, `AUTOMATION_POLL_BATCH` | 60, 50 |
| `AUTOMATION_MIN_INTERVAL_MINUTES` | 60 |
| `AUTOMATION_LEASE_SECONDS`, `AUTOMATION_MAX_ATTEMPTS` | 300, 3 |
| `AUTOMATION_RUN_TIMEOUT_SECONDS` | 600 |
| `AUTOMATION_ORG_CONCURRENCY` | 2 |
| `AUTOMATION_MAX_ACTIVE_PER_USER`, `AUTOMATION_MAX_ACTIVE_PER_ORG` | 10, 200 |
| `AUTOMATION_RUN_MAX_COST_USD`, `AUTOMATION_ORG_MONTHLY_BUDGET_USD` | 0.25, 20 |
| `AUTOMATION_RESULT_RETENTION_DAYS`, `AUTOMATION_RUN_RETENTION_DAYS` | 90, 180 |
| `CELERY_QUEUE_AUTOMATIONS` | the default queue |

Poll time, interval, batch, lease, and attempts follow the values of evaluation schedules and agent
runs. The others are starting values for the pilot.

Metrics: runs by recipe and outcome, minutes between planned and real start, active runs, time per
step, model calls, cost, runs without a model call, paused by reason, notices sent. Alerts: oldest
due automation waits more than 15 minutes; more than one in five runs fails within an hour; no poll
for five minutes. Logs: run, automation, and organization ID, step, code, duration.

## T9 Failure modes

| Failure | Behaviour | Test |
|---|---|---|
| Beat runs twice | Second claim changes no row | Two polls at once |
| Worker dies | Lease ends, run starts again | Kill between steps |
| Message arrives twice | Final state or lease stops it | Execute twice |
| Broker down | Outbox row waits | Publish fails, later succeeds |
| Email fails | Result is safe in the app; the delivery has its own retry and key per result and person | Failing provider |
| Model provider down | Retry, then "did not work today"; the memory stays, so nothing is missed | Failing model |
| Owner removed during a run | Step 6 stops it; nothing is saved | Remove between steps |
| Document deleted during a run | Its parts are dropped in step 7, which locks the source rows | Delete between steps |
| Flag off during a run | Run ends as `cancelled` | Switch between steps |
| Organization budget race | Reservation under a row lock | Parallel runs |
| Many changes at once | One wake per bucket, caps, "and 34 more" | 5,000 documents |
| Recipe bug | `AUTOMATIONS_DISABLED_RECIPES` | Setting |

Open technical questions, to be answered in the named package: time of the permission filter on
large organizations (AU-07, measure on PostgreSQL); whether A3 needs the small model at all once
search scores are measured (AU-13); storage needed for earlier versions (AU-15).

## T10 API for the pages

Built. Exact types: `frontend/openapi.json` and `frontend/src/lib/api/generated/schema.d.ts`,
tags `automations` and `admin`. The API returns codes; the pages have the sentences in six
languages. While the flag is off every route returns 403.

**Order of calls**

1. Show the gallery: `GET /automations/gallery`. `required` names the settings without a default.
   `cost` is `none` or `low`.
2. Fill the card: `POST /automations/draft` with `text` and `timezone` of the browser. For
   **Repeat this** below an answer send the question with `repeat_question: true`; no model is
   asked. `matched: false`: treat the text as a normal question.
3. Preview: `POST /automations/preview` returns 202 with a run. Read `GET /automations/runs/{id}`
   until `status` is not `queued` or `running` (or wait for the event), then read `result_id`.
4. Turn on: `POST /automations` with the header `Idempotency-Key` (8 to 80 characters, one per
   card) and `preview_run_id`. If the settings are those of the preview, it becomes the first
   result and nothing is told twice.
5. Edit: `PATCH` with the `revision` that was read; 409 `revision_conflict` means read again. Other
   settings clear the memory: the next result looks back seven days. A new name, time, or option
   does not.

**Lists**

- `GET /automations` returns all own automations, `limits`, and `switch`: `on`,
  `disabled_by_admin`, `paused_by_operator`, or `feature_disabled`. `unused: true` means that none
  of the last eight results with news was opened: ask "Is this still useful?".
- `GET /automations/results` has `next_cursor` and `unread`. It holds counts only. `kind` is `news` or
  `nothing_new`; only news counts as unread. The page marks a result as read with
  `PUT .../read` when it is opened; reading it by `GET` does not.
- `GET /admin/automations` never holds settings or results. `needs_attention=true` filters.
- Event `automation.result` (stream `/events/stream`) goes to the owner only: `automation_id`,
  `run_id`, `result_id` (may be null), `status`. Read the lists again.

**Parts of a result.** `parts` are in the order to show. Read `type` and `content`:

| `type` | `content` |
|---|---|
| `text` | `role` `answer` or `summary`: `text` with marks such as [1], and `citations` (`index`, `document_id`, `chunk_id`, `filename`, `page`, `snippet`) |
| `text` | `role` `notice`: `code` `not_found`, `summary_no_budget`, `summary_failed`, or `removed_not_counted` |
| `list` | One row. `group` `new`, `changed`, `gained` (now visible to you): `document_id`, `title`, `source` (null: uploaded), `at` |
| `list` | One row. `group` `match` or `maybe` ("May also be about this"): `document_id`, `title`, `at`, `quote`, `page`, `chunk_id` (the last three may be null: only the name fits) |
| `table` | One row. `group` `dates`: `document_id`, `title`, `kind` (`expiry`, `review`, or `field` with `label`), `date`, `days_left` (negative: passed), `owner`, `is_new` |
| `table` | One row. `group` `source_problems`: `connection_id`, `name`, `problem`, `since`, `is_new` |
| `figures` | `name` `more`, `removed`, `without_date`, or `not_looked_at`, and `value` |
| `hidden` | Empty. "Part of this result is hidden because you can no longer open its source." At most one, at the end |

`problem` is `sign_in_needed`, `connection_error`, `too_many_requests`, or `sync_failed`. Titles,
text, and quotes come from documents: show them as text, never as HTML.

**Codes**

| Where | Codes |
|---|---|
| `status` of an automation | `active`, `paused` |
| `pause_reason` | `paused_by_user`, `paused_by_admin`, `ended`, `failing`, `source_removed`, `place_not_readable`, `recipe_not_allowed`, `settings_invalid`, `owner_left`, `owner_not_allowed`, `taken_over`, `imported` |
| `status` of a run | `queued`, `running`, `finished`, `skipped`, `failed`, `cancelled` |
| `outcome` of a run, `last_outcome` | `news`, `nothing_new`, `budget_reached`, `quota_reached`, `missed`, `previous_active`, `failed`, and a reason above |
| `outcome` of a failed run | `timeout`, `internal_error`, `worker_lost`, `edited`, or a code of the chat pipeline: show one sentence, "It did not work today" |
| `notes` of a draft | `place_not_found`, `time_not_understood`, `not_understood` |
| Errors | T7, and 403 `sign_in_required` and `paused_by_admin`; 404 `run_not_found`, `result_not_found`; 409 `automation_paused` (turn it on first), `idempotency_conflict`, `result_hidden`, `result_empty` (nothing to ask about), `owner_active`, `already_yours` |

`settings_invalid`, `scope_empty`, and `interval_too_short` have `details.field`, such as
`settings.topic`. Wrong types and unknown fields are the usual 422 of the API.

**What the pages must add**: the event type and the notice types `automation_result` and
`automation_paused` in the client; links `/automations?result=`, `/automations?automation=`,
`/automations?tab=mine`, and `/admin/ai/automations`, which notices and emails use already; the
usage area `automation`; the e-mail preference `automation_result`.

## T11 Built differently

| Design | Built | Reason |
|---|---|---|
| `cron` with `calendar_rule` | A typed schedule (`daily`, `weekdays`, `weekly`, `monthly` on day 1 to 28, `monthly_first`, `on_change`, `manual`); cron is made from it | No wrong combination can be stored. "Last day of the month" is not offered |
| Run timeout 600 s with renewed lease | 240 s, lease 300 s, no renewal | A run is short; a setting check keeps the lease longer |
| `gather`, `think`, `check` | One `run` function per recipe that returns an outcome | The engine alone saves and sends; a test checks the imports |
| Steps in `step_log` | Counts, tokens, cost, and outcome per run | Enough for "why"; steps can follow in AU-13 |
| Preview without an automation | A `draft` row, deleted after a day | Memory and first result carry over |
| Budget from the sum of runs | An amount on the settings row of the organization | Deleting an automation gives nothing back |
| A3 with one generated sentence | The passage itself | No model text without need, and nothing to invent |
| Same mail at once | One e-mail per 15 minutes and person | Fewer e-mails; it can be 16 minutes late |
| A3 beyond 50 changed documents | The rest is looked at in the next run (`not_looked_at`) | Bounded cost |
| Admin can always take over | Only when the owner is gone | Settings are private while the person is here |
| Answer cache allowed | Not used | A result must show the present state |

Not measured yet: the permission filter on large organizations, the similarity limit of A3
(`AUTOMATION_TOPIC_MIN_SIMILARITY`), and the quality sets of plan 9.1 with a real model (AU-13).
