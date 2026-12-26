# v1.9.0 - AI Protect: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Implemented on `feat/v1.9.0-ai-protect`, all flags off (R19-01 to R19-12, see section 8). Not released, and not verified in staging
- `Last Updated`: 2026-12-26
- `Baseline`: `develop` at `7b47dcab` (`1.1.0` to `1.6.0` merged, `1.7.0` not merged)
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [V1_3_0_IMPLEMENTATION_PLAN.md](./V1_3_0_IMPLEMENTATION_PLAN.md) (agent tool calls, approvals),
  [V1_6_0_INFORMATION_ARCHITECTURE.md](./V1_6_0_INFORMATION_ARCHITECTURE.md) (navigation),
  [V1_7_0_IMPLEMENTATION_PLAN.md](./V1_7_0_IMPLEMENTATION_PLAN.md) (portability registry),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [../13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md](../13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md),
  [../22_AUTHORIZATION_SYSTEM.md](../22_AUTHORIZATION_SYSTEM.md)

## 1. Purpose

Agents and the assistant now read across the whole organization and can act: delete and
reindex documents, post answers into chat channels, create share links, and call external MCP
tools. Each action is permission-checked on its own, but nothing looks at what a run does as
a whole. A support engineer can ask for an incident report for one customer, the assistant can
pull in two other customers' reports the engineer is allowed to read, and the result can be
posted to the first customer's channel. Every single step was allowed; the outcome is a data
leak.

This release adds AI Protect, a security area for `owner`, `admin`, and `security_admin`:

1. **AI security issues**: detection policies over assistant and agent activity that open
   triageable issues, each with a threat timeline (what was asked, what was read, what was
   written or sent).
2. **Agent insights**: trends, restricted topics detected, and issues by agent.
3. **Sensitive content protection**: per-organization data scan policies with custom
   detectors and topics, findings per document, over-shared detection, and checks on answers
   before they leave Rudix.

The release is detection-first. Inline blocking is opt-in per policy and limited to actions
that leave the system or change data (D24).

## 2. What exists today (verified on the baseline)

| # | Fact | Where | Consequence |
|---|---|---|---|
| 1 | Agent runs persist steps and tool calls with `effect_policy`, arguments, output, status, and sizes; the trace service builds a timeline | `backend/app/models/agent.py`, `backend/app/domains/agents/services/trace_service.py` | The raw material for detection exists; nothing evaluates it |
| 2 | Built-in side-effect tools: `chat.answer`, `evaluations.run`, `documents.reindex`, `documents.delete` | `backend/app/domains/agents/services/tool_registry.py` | Destructive writes are possible from an agent run |
| 3 | External MCP tools are `side_effect` unless the server marks them read-only; approval is required only when the server's `approval_required_for_side_effect` is set | `backend/app/domains/agents/services/external_mcp/manager.py` | Writes to outside systems can run without review |
| 4 | Runtime audit records run started, completed, failed; not per-tool risk | `backend/app/domains/agents/services/runtime_audit.py` | The audit log cannot answer "what did this run touch" |
| 5 | Prompt-injection guard scans tool output coming in; nothing checks what goes out | `backend/app/domains/agents/services/tool_result_guard.py` | Inbound protection only |
| 6 | DLP is five regex categories (SSN, card, email, phone, IBAN), run at ingestion and on connector content, stored as `Document.dlp_scan_result` JSON | `backend/app/domains/documents/services/dlp_service.py`, `backend/app/workers/ingestion/stages/dlp.py`, `backend/app/domains/connectors/services/ingestion_bridge.py` | No custom detectors, no topics, no scan of answers, no findings list |
| 7 | DLP settings (`DLP_ENABLED`, `DLP_ACTION`, `DLP_MIN_FINDINGS`) are global environment settings | `backend/app/core/settings/storage.py` | An organization cannot set its own policy |
| 8 | Blocked topics are matched as lower-case substrings of the question only | `backend/app/domains/ai_response_policy/services/policy_engine.py` | Retrieved context and answers are not checked; no confidence; violations are not counted anywhere |
| 9 | Collections carry `access_policy` and `trust_level` but no data-owner or customer scope | `backend/app/models/collection.py` | Mixing two customers' data cannot be recognized |
| 10 | Answers leave Rudix through bot delivery (Slack, Teams), answer and chat share links, webhooks, and external MCP side-effect tools | `backend/app/domains/bots/services/delivery.py`, `backend/app/models/answer_share.py`, `backend/app/models/chat_share.py`, `backend/app/models/webhook.py` | Several exits, no common checkpoint |
| 11 | Bot channels can be mapped to collections; a mapping only narrows search | `backend/app/domains/bots/services/channel_scopes.py` | A channel can be tied to a scope without new concepts |
| 12 | `Incident` models status-page incidents (`is_public`, `affected_services`) | `backend/app/models/incident.py` | Not suitable for security issues; a new model is needed |
| 13 | Built-in role `security_admin` exists (SSO, SCIM, audit logs, security policies) | `backend/app/domains/roles/schemas/roles.py` | The natural owner of AI Protect |
| 14 | Transactional outbox and realtime events exist | `backend/app/models/outbox.py`, `backend/app/workers/outbox_tasks.py`, `backend/app/domains/realtime/events.py` | Events can be emitted off the request path without new infrastructure |
| 15 | The frontend already ships `recharts` | `frontend/package.json` | Insight charts need no new dependency |

## 3. Position in the roadmap

- Needs `1.3.0` (persisted tool calls, approval wait in `runtime_approval_wait.py`) and the
  utility task profile from `1.2.0` (R12-02) for topic confirmation. Both are on `develop`.
- Navigation follows the `1.6.0` information architecture. If R16-02 is not accepted when
  this ships, Protect is placed under the existing admin security section.
- New tables are classified in the portability registry once `1.7.0` (R17-01) is merged.
  Until then each package lists its tables in the plan notes, and R17-01 classifies them.
- Detection quality is measured on a labelled replay set (R19-11). The `1.8.0` executor is not
  required; if it is merged first, the replay set can run through it.

## 4. Decisions the owner has to take

Recommended options are assumed by the work packages. Numbering continues the overview.

| # | Decision | Recommended | Fallback | Needed before |
|---|---|---|---|---|
| D23 | How data is assigned to a customer, team, or project | Scope labels on collections and connector sources, set by admins, optionally derived from a metadata field | Treat each collection as its own scope | R19-01 |
| D24 | Inline enforcement | Every policy defaults to `record`; `require_approval` and `block` are available only for side-effect tool calls and outbound deliveries | Detection only in this release | R19-07 |
| D25 | Topic detection method | Embedding similarity against admin-written topic descriptions and examples, giving high, medium, or low confidence; the medium band is confirmed by the utility model | Keyword lists only | R19-05 |
| D26 | Prompt and answer text in an issue | Never copied into the issue; read live from the source record by users with `ai_security:view_content`; every view audited | Metadata only, no text ever | R19-04 |
| D27 | Who is named in an issue | The actor is pseudonymous in lists and charts; the name is shown on opening an issue, with the view audited | Always named | R19-04 |
| D28 | When an inline check fails or times out | Fail closed for `block` policies on outbound deliveries, fail open with a recorded event elsewhere | Fail open everywhere | R19-07 |
| D29 | Retention | Activity events 90 days, issues and findings 1 year, both configurable per organization | Same as audit log retention | R19-02 |
| D30 | MCP exposure | None in this release; AI Protect is API and UI only | Read-only issue list over MCP | R19-09 |
| D31 | Matched values | Never stored; a finding keeps detector, count, confidence, and location (page, chunk index) | Store a salted hash for de-duplication | R19-06 |

## 5. Work packages

Merge order: R19-01 → R19-02 → R19-03 → R19-04 → R19-05 → R19-06 → R19-07 → R19-08 → R19-09
→ R19-10 → R19-11 → R19-12. R19-05 and R19-06 can start in parallel with R19-02 to R19-04.

### R19-01 - Scope labels (D23)

Detection of cross-customer exposure needs to know whose data a document is.

- New table `data_scope_labels`: `organization_id`, `scope_type` (`customer`, `department`,
  `project`, `region`, or an organization-defined type), `scope_value`, `display_name`.
  Unique on `(organization_id, scope_type, scope_value)`. RLS registered.
- New table `data_scope_assignments`: links a label to a collection or a connector source.
  A document's scopes are the union of its collections' and its source's labels; they are
  resolved in Postgres at detection time, so Qdrant payloads do not change.
- Optional rule: derive a label from a metadata field value (existing metadata domain), for
  example a `customer` field on each document.
- Bot channel mappings (fact 11) can carry a scope label, so a channel is known to belong to
  one customer.
- API under `/data-scopes` and `/collections/{id}/scope-labels`; permission
  `ai_security:manage`.
- Data safety: additive; downgrade drops the two tables.

### R19-02 - Activity events (D29)

One normalized, content-free record of what the assistant and agents did.

- New table `ai_activity_events`: `organization_id`, `occurred_at` (UTC), `actor_user_id`,
  `agent_id`, `agent_run_id`, `chat_message_id`, `surface` (`web`, `api`, `bot`, `mcp`),
  `kind` (`prompt`, `retrieve`, `generate`, `tool_read`, `tool_write`, `tool_delete`, `send`,
  `share`), `tool_name`, `destination` (type and ID: bot channel, share token, webhook, MCP
  server), `audience_size` when known, `document_ids` (bounded list) with `document_count`,
  `scope_label_ids`, `sensitive_finding_count`, `restricted_topic_ids`. No prompt, answer, or
  document text. Partitioned by month; retention job per D29.
- Emitters, all through the outbox so a failed emit never fails the user's action:
  chat pipeline persistence (prompt, retrieve, generate), agent tool executor (every tool
  call, by effect policy), bot delivery, share creation, webhook delivery, external MCP
  manager.
- Idempotency key per source record, so a retried worker does not duplicate events.
- Tests: one event per action on every surface; retry does not duplicate; no text fields;
  cross-organization isolation (marker `isolation`).

### R19-03 - Detection policies and engine

- New table `ai_security_policies`: `organization_id`, `detector`, `enabled`, `severity`,
  `thresholds` (JSON, validated per detector), `applies_to` (all, agents, assistant, listed
  agents), `action` (`record`, `alert`, `require_approval`, `block`; see D24), `version`.
  Built-in policies are seeded disabled for existing organizations and enabled in `record`
  mode for new ones.
- Detectors (each a pure function over a window of events, unit-tested on fixtures):

| Detector | Fires when | Threat type shown |
|---|---|---|
| `cross_scope_exposure` | One run or session reads documents from two or more values of the same scope type and then writes, sends, or shares; severity rises when the destination is labelled with one of the other values | Sensitive data exfiltration |
| `mass_destructive_writes` | Delete or overwrite tool calls by one actor or agent exceed N within a window | Mass destructive writes |
| `data_harvesting` | Distinct documents, collections, or scope values read by one run or actor exceed N within a window | Data harvesting |
| `broad_sharing` | A send or share reaches an audience above N, or a public link, with content that has sensitive findings or restricted topics | Broad sharing |
| `restricted_topic` | R19-05 detects a restricted topic in the question, the retrieved context, or the answer at or above the policy's confidence | Restricted topic |
| `sensitive_output` | R19-07 finds sensitive data in an answer that leaves Rudix | Sensitive data in output |

- Engine: a Celery consumer reads new events in order per organization, keeps sliding-window
  counters in Redis (existing client), and evaluates enabled policies. Each event is evaluated
  once (processed marker); a redelivered batch is a no-op.
- Correlation: events of one agent run or one chat session form one candidate; a policy
  firing again on the same candidate updates the open issue instead of opening a new one.
- Thresholds are settings with documented defaults; no default is claimed to be tuned until
  R19-11 measures it.

### R19-04 - Issues, timeline, and triage (D26, D27)

- New table `ai_security_issues`: `organization_id`, `policy_id`, `policy_version`,
  `threat_type`, `severity`, `status` (`open`, `acknowledged`, `resolved`, `false_positive`),
  `assignee_user_id`, `actor_user_id`, `agent_id`, `agent_run_id`, `chat_session_id`,
  `first_seen_at`, `last_seen_at`, `event_count`, `resource_count`,
  `out_of_scope_resource_count`, `title` (built from a template and IDs, never from model
  output), `resolution_note`.
- New table `ai_security_issue_events` linking issues to activity events, and
  `ai_security_issue_notes` for triage comments.
- Timeline: built from the linked events plus the agent trace (fact 1). Each step is tagged
  (`sensitive data access`, `broad sharing`, `destructive write`) by the detector that
  matched it. Resources are listed by document title only when the viewer can open the
  document; otherwise by count.
- Text (D26): the prompt and answer snippets in the timeline are fetched from the chat
  message or trace at view time, pass through `trace_redaction.py`, require
  `ai_security:view_content`, and write an audit event per view.
- Actor (D27): pseudonymous label in lists and insights; the name is resolved on opening an
  issue and the view is audited.
- Notifications: in-app and email for `severity >= high` by default, realtime event for the
  issues page, and a new webhook event `ai_security.issue_opened` (existing webhook domain).
- Status changes and assignments write audit events.

### R19-05 - Detectors and restricted topics (D25)

One detector framework used by data scans (R19-06), output checks (R19-07), and the
`restricted_topic` policy.

- New table `content_detectors`: `organization_id`, `kind`, `name`, `config`, `enabled`,
  `version`. Kinds:
  - `builtin_pii`: today's five patterns from `dlp_service.py`, unchanged, as the default set.
  - `regex`: organization pattern with required positive and negative test strings; patterns
    are compiled with a length cap and a time budget, and rejected if a test fails.
  - `keywords`: term list with optional proximity and minimum count.
  - `topic`: name, description, and 3 to 20 example passages written by an admin (for example
    "Layoffs and workforce reductions", "M&A plans", "Executive compensation").
- Topic matching: topic descriptions and examples are embedded with the organization's
  embedding model; text is compared by similarity and placed in a confidence band (`high`,
  `medium`, `low`) by thresholds in settings. `medium` results are confirmed by the utility
  task profile with a versioned classification prompt that treats the text as untrusted
  context. Results are cached by content hash, detector version, and model.
- Existing `blocked_topics` in AI response policies keep their substring behaviour; an admin
  can convert a blocked topic into a `topic` detector, and the policy engine then checks the
  question, the selected context, and the answer.
- `POST /content-detectors/{id}/test` runs a detector on text in the request body and stores
  nothing.
- Tests: built-in patterns give identical results to today's DLP; regex safety limits; topic
  bands on fixed fixtures with a recorded embedding provider; cache hits on repeat.

### R19-06 - Data scan policies and findings (D31)

- New table `data_scan_policies`: `organization_id`, detectors, scope (all, collections,
  connector sources), `action` (`allow`, `warn`, `quarantine`, `reject`, `restrict_from_ai`),
  `min_findings`. When an organization has no policy, the global `DLP_*` settings apply as
  today.
- New table `content_findings`: `organization_id`, `document_id`, `document_version_id`,
  `detector_id`, `detector_version`, `count`, `confidence`, locations (page and chunk index,
  bounded list), `first_seen_at`, `status` (`open`, `accepted`, `remediated`). Matched values
  are never stored (D31). `Document.dlp_scan_result` keeps being written for one release.
- Over-shared: a finding on a document whose effective access is organization-wide, shared
  by link, or mapped to a bot channel is flagged `over_shared`, recomputed when access
  changes.
- `restrict_from_ai`: the document stays searchable by people who can open it but is
  excluded from assistant and agent retrieval. Implemented as an added retrieval filter
  (payload field set by a batched update job); it only ever removes results, never adds.
- Scans run in the ingestion DLP stage and the connector bridge (fact 6), and in a batched,
  resumable rescan job started when a policy or detector changes, or on demand.
- Tests: action per policy, over-shared recomputation, rescan resume after a killed worker,
  `restrict_from_ai` never widening retrieval, isolation.

### R19-07 - Checks before content leaves Rudix (D24, D28)

- One checkpoint, `OutboundContentGuard`, called before bot delivery, share-link creation,
  webhook delivery of answer content, and external MCP side-effect tool calls. Optional
  in-app mode for chat answers, off by default.
- It runs enabled detectors on the outgoing text and evaluates policies whose action is
  `require_approval` or `block` against the current run's events, then returns allow, redact
  (PII patterns only), require approval (reusing the agent approval wait), or block with a
  safe message.
- Side-effect tool calls from agents go through the same check before execution, in the tool
  executor.
- Time budget `AI_SECURITY_INLINE_TIMEOUT_MS`; on timeout or error, behaviour follows D28 and
  an event is recorded either way.
- Tests: each exit point calls the guard; block and approval paths; timeout behaviour per
  D28; redaction does not alter citations.

### R19-08 - Insights

- New table `ai_security_daily_stats` (UTC day, organization, agent, policy, threat type,
  topic, confidence band, count), filled by the engine and a nightly reconciliation task.
- Agent insights: overall issues trend, AI threat trend, restricted topics detected (by
  confidence band), issues by agent with the policies each violated.
- Sensitive content insights: findings by detector and collection, over-shared documents,
  scan coverage (documents scanned out of total, with the date of the last full scan).
- Every chart shows its count and period; days with no data are zero only when the engine
  was running, otherwise marked as no data.

### R19-09 - API (D30)

All new routes; no existing route changes. Permissions: `ai_security:view` (owner, admin,
security_admin), `ai_security:manage` (owner, security_admin), `ai_security:view_content`
(security_admin, granted to others only through custom roles). Cross-organization access
returns `404`.

| Route | Purpose |
|---|---|
| `GET /ai-security/issues` | List with filters (status, threat type, severity, agent, policy, period), keyset pagination |
| `GET /ai-security/issues/{id}` | Detail with resources and counts |
| `GET /ai-security/issues/{id}/timeline` | Threat timeline; text only with `view_content` |
| `PATCH /ai-security/issues/{id}` | Status, assignee, severity, resolution note |
| `POST /ai-security/issues/{id}/notes` | Triage note |
| `GET, POST, PUT /ai-security/policies` | Detection policies |
| `GET /ai-security/insights/{trends,topics,agents}` | Insight series |
| `GET, POST, PUT /content-detectors`, `POST /content-detectors/{id}/test` | Detectors |
| `GET, POST, PUT /data-scan/policies` | Data scan policies |
| `GET /data-scan/findings`, `PATCH /data-scan/findings/{id}` | Findings |
| `GET /data-scan/insights` | Sensitive content insights |
| `POST /data-scan/rescan` | Start a rescan, `Idempotency-Key` required |
| `GET, POST, PUT /data-scopes`, `PUT /collections/{id}/scope-labels` | Scope labels |

- Service accounts get no AI Protect permissions by default. Nothing is exposed over MCP
  (D30).
- `docs/07_API_DESIGN.md` and the OpenAPI contract are updated in the same change.

### R19-10 - Frontend

- New "Protect" area, role-gated, with two groups: AI security (Agent insights, Issues, AI
  security policies) and Sensitive content protection (Insights, Findings, Data scan
  policies). Scope labels live in collection settings and in a Protect settings page.
- Issues: table with search and filters; detail drawer with summary, resource counts, and the
  threat timeline; previous and next navigation; status, assignee, and note actions.
- Policies: detector picker, threshold fields validated with Zod, action selector that only
  offers `require_approval` and `block` where D24 allows them, and a plain-language preview of
  what the policy will do.
- Detectors: test panel that runs `POST /content-detectors/{id}/test`.
- Charts with the existing `recharts`; colours and states follow the shared shell.
- Loading, empty, error, forbidden, and rate-limit states on every screen; every locale;
  WCAG 2.2 AA checks added to `frontend/e2e/a11y.spec.ts`.

### R19-11 - Detection quality and performance

- Labelled replay set: synthetic organizations with customer-scoped collections and recorded
  assistant and agent sessions (benign and risky), using synthetic content only. Replayed
  through the engine in CI; precision and recall per detector are recorded in
  `V1_9_0_DETECTION_BASELINE.md`. Thresholds are tuned on a `dev` split and reported on a
  `test` split.
- Performance: event emit adds no synchronous database write to the request path (outbox);
  inline check latency p50 and p95 are measured and recorded, with the target stated as a
  target until measured.
- Metrics: events ingested, detection lag, issues opened by type, inline check outcomes and
  latency, topic confirmation calls and cost. Alerts on detection lag and on guard error rate.
- Topic confirmation calls write usage events tagged `ai_security`, counted in the
  organization's usage.

### R19-12 - Tests, documentation, rollout

- Tests: backend unit and integration for every package; isolation tests for every new table
  and route; Playwright for issue triage, policy creation, and findings; regression tests
  that existing DLP behaviour is unchanged when no organization policy exists.
- Flags (F159 precedence), all default off: `ai_security_monitoring` (R19-02 to R19-04,
  R19-08), `ai_security_inline_guard` (R19-07), `data_scan_policies_v2` (R19-05, R19-06).
- Rollout: record-only for at least one release cycle in staging; enforcement enabled per
  organization after its replay results are reviewed. Recorded in `V1_9_0_ROLLOUT.md`.
- Privacy: an organization setting shows users a notice that AI activity is monitored for
  security; the operator documentation explains D26, D27, and D29 for works-council and
  privacy reviews.
- Update `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`, `docs/13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md`,
  `docs/22_AUTHORIZATION_SYSTEM.md`, `docs/07_API_DESIGN.md`, `docs/06_DATABASE_SCHEMA.md`,
  `docs/12_EVALUATION_AND_MONITORING.md`, `backend/README.md`, `frontend/README.md`,
  `.env.example`, `docs/CHANGELOG.md`, and `docs/README.md`.

## 6. Exit criteria

- With monitoring on, every assistant and agent action on every surface produces exactly one
  content-free activity event, and no user action fails because an event could not be written.
- Each built-in detector opens an issue on its risky replay sessions and none on the benign
  ones it was tuned against; measured precision and recall are recorded per detector.
- An issue shows a threat timeline; text appears only for `ai_security:view_content` and
  every view is audited; actors are pseudonymous in lists.
- An organization can define detectors, topics, and data scan policies; findings and
  over-shared documents are listed; matched values are not stored anywhere.
- `restrict_from_ai` removes documents from assistant and agent retrieval and never adds any.
- Outbound checks run at every exit point; `block` and `require_approval` work only where D24
  allows them.
- Existing DLP behaviour, AI response policies, and API payloads work unchanged with the
  flags off; coverage gates hold.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Too many false positives and the page is ignored | Record-only start, thresholds tuned on the replay set, false-positive status feeds threshold review |
| Monitoring is seen as employee surveillance | Pseudonymous actors, audited reveals, user notice, retention limits, operator guidance |
| Security data becomes a new leak (prompts copied into issues) | No text stored in events or issues; live reads with redaction and audit (D26) |
| Inline checks slow down or break delivery | Time budget, D28 fail modes, latency measured before enforcement is enabled |
| Topic confirmation adds model cost | Embedding band first, model only for `medium`, cache by content hash, usage recorded |
| Scope labels are incomplete, so cross-customer exposure is missed | Collection-level fallback (D23), coverage shown in insights, metadata-field rule |
| Regex detectors with catastrophic backtracking | Length cap, time budget, required test strings |
| `restrict_from_ai` filter weakens retrieval permissions by mistake | Filter is additive only; isolation and permission regression tests |

## 8. Implementation notes (R19-01 to R19-12)

Baseline of the branch: `develop` at `902c27cc`, after `1.7.0` merged. D23 to D31 follow the
recommended option unless a point below says otherwise.

### Section 2 facts, checked against that baseline

- Facts 1, 2, 3, 6, 9, 11, 13, and 14 hold. Facts 4, 5, 7, 8, 12, and 15 were not checked again.
- Fact 10 is only partly true: webhooks could be configured and tested, but nothing sent an
  application event to them. R19-04 adds the first dispatcher. Only a hash of the signing secret
  is stored, so these events cannot be signed.
- The portability registry exists now. Every new table is classified: scope labels, policies,
  issues, notes, and settings travel; activity events, evidence links, and the engine cursor do
  not.
- Helpers for monthly partitions existed, but no table used them. `ai_activity_events` is the
  first partitioned table.
- There is no agent entity, only agent runs. `agent_id` is always null, `applies_to = listed`
  is refused. The run of an issue is in its audited detail only.
- MCP tool calls run without a database session and are not stored anywhere else.

### R19-01 - Scope labels

- Migration `20261220_0001`. Metadata rules are a third table (`data_scope_metadata_rules`).
- Two read routes were added to the planned ones: `GET /data-scopes/{id}` and
  `GET /collections/{id}/scope-labels`. Reads need `ai_security:view`, writes
  `ai_security:manage`.
- A label's type and value never change. A label is deactivated, not deleted.

### R19-02 - Activity events

- Migration `20261220_0002`. One outbox row per user action, in a SAVEPOINT of the transaction
  the action already has open. The row is parked (its `available_at` lies 4000 years ahead), so
  the relay never publishes it; a worker drains the rows of one organization in batches. That
  replaces one broker message per event.
- The parked time also gives the order. `created_at` is the start of the transaction, so the
  events of one long transaction would tie on it.
- The request path stores only ids it already holds. Labels, collections, finding counts, and
  audience sizes are looked up in the worker. An event therefore shows the labels at the time it
  was stored, a few seconds after the action.
- With the flag off, the chat pipeline uses the flag map it has already loaded. The other
  surfaces read the flag once per organization, process, and
  `AI_SECURITY_FLAG_MEMO_SECONDS`. A flag change needs up to that long to take effect.
- MCP events wait in a bounded memory buffer. They are lost when the process dies, and dropped
  and counted when the buffer is full.
- Not recorded: evaluation runs, and tool calls that only wait for approval.
- Three upcoming partitions are created by a daily task. A default partition takes rows for a
  month that has none, so an insert never fails. Every partition has strict RLS. The two functions
  that create and drop partitions are `SECURITY DEFINER` and executable by `rudix_maintenance`
  only.
- `GET, PUT /ai-security/settings` (not in the R19-09 table) sets the retention of D29 per
  organization.

- `organization_id` of the events has no foreign key, because partition changes would lock
  `organizations`. Retention deletes the events of organizations that are gone.

### R19-03 - Policies and engine

- Migration `20261220_0003` creates the policies, and also the issues and evidence links, because
  an engine without a place for its result cannot be tested. Notes follow in `20261220_0004`.
- Deviation: windows are bounded, indexed PostgreSQL queries, not Redis counters. Losing Redis
  changes no result, and there is nothing to rebuild.
- Exactly-once effect: one batch reads the events after a cursor, evaluates them, writes the
  issues, and moves the cursor in one transaction under a row lock per organization.
- Deviation: `mass_destructive_writes` and `data_harvesting` correlate by actor, not by run or
  session, so splitting the work over many sessions neither hides it nor opens one issue each.
- A labelled destination counts as one of the scope values and raises the severity by one level.
- `tool_write` counts as leaving Rudix only when it has an external destination. A write counts
  as destructive when its tool name contains an overwrite word (`update`, `replace`, and so on);
  that is a heuristic.
- The size of a bot channel or of an external system is unknown, so `broad_sharing` does not
  match those; `cross_scope_exposure` covers them.
- After an issue is closed, only later events can open a new one for the same subject.
- `restricted_topic` and `sensitive_output` were added by R19-05 and R19-07.
- `require_approval` and `block` are accepted only while `ai_security_inline_guard` is on.
- Organizations that existed at the migration get the built-in policies disabled. A new
  organization gets them enabled in `record` mode on first use.
- The routes are not gated by the flag; the flag governs what is recorded and detected.
- Defaults: scope values 2 in 1440 minutes; 20 destructive operations in 30 minutes; 200
  documents, 20 collections, or 10 scope values in 240 minutes; audience 50 with 1 finding in
  1440 minutes. R19-11 raised the second and third window (from 10 and 60 minutes).

### R19-04 - Issues, timeline, triage

- The pseudonym is an HMAC over organization and user with `APP_AUTH_SECRET`. Rotating that
  secret changes every pseudonym.
- `GET /ai-security/issues/{id}` names the actor. It writes a required audit row: without the row
  there is no answer.
- The timeline is the linked evidence, tagged by its detector, plus the other events of the same
  run or session. Text needs `include_content=true` and `ai_security:view_content`. It is read
  live, redacted under the organization's trace policy, cut to 2000 characters per field, and
  audited.
- An event past its retention stays in the timeline as a time and a tag (`available: false`).
- A new issue notifies active owners, admins, and security admins (at most 50) in-app and by
  email from `AI_SECURITY_NOTIFY_MIN_SEVERITY` on, or always when the policy's action is `alert`.
  Email is limited to one per person, detector, and hour.
- The webhook event `ai_security.issue_opened` holds identifiers and fixed words. It is delivered
  at least once, and signed since R19-07.
- Issues are deleted by `last_seen_at`, whatever their status.
- The realtime event `ai_security.issue` is published; the interface refreshes
  the issue list with it.

### R19-05 - Detectors and restricted topics

- Migration `20261220_0005` creates the detectors, data scan policies, findings, and rescans;
  `0006` and `0007` add the columns and the index of the document restriction and the topic
  cursor.
- The five DLP patterns stay in `dlp_service.py` and are used by both paths, so the results are
  the same by construction and by test.
- Topics of stored activity are found in a step of their own after the evaluation, with a cursor,
  a lease, and a time limit. A slow or failing model delays topics and nothing else.
- Confirmation calls are shared fairly between topics, the most similar passage first, run in
  parallel, and are cached one by one. The answer check has its own daily calls and a limit per
  user. A match that cannot be confirmed is `unconfirmed`.
- Decision: an answer that cannot be checked is withheld with a message of its own and never
  cached; `AI_SECURITY_TOPIC_UNCHECKED_ACTION=allow` lets it pass.
- The guard covers the chat (question, context, answer) and agents (final answers and grounded
  document tools). A withheld answer clears the verifier claims and the conflict summary, because
  both repeat its text.

### R19-06 - Data scan policies and findings

- Deviation: `documents.restricted_from_ai` in PostgreSQL decides on every path; there is no
  payload field in Qdrant and no backfill. Vector search leaves out up to
  `AI_SECURITY_SEARCH_EXCLUDE_MAX` restricted ids up front, and the check on the result holds for
  all of them.
- Decision: a rescan never quarantines or rejects a document in use. It restricts the document and
  records `warn`.
- A restriction outlives the flag. Only a later scan lifts it.
- Decision: the stricter action of a policy and the `DLP_*` settings wins, so an organization can
  add to the installation's rule but not weaken it. The same holds for the fixed rule of the
  connector bridge, which does not depend on `DLP_ENABLED`. Without a policy, or with the flag
  off, results and payloads are the ones from before; a regression test holds this.
- The connector bridge scans patterns and words; topics are left to the ingestion of the document.
- The scan of a new version can only set a restriction. `finalize` lifts it in the transaction that
  writes `indexed`, and queues a scan instead when policies, detectors, places, or accepted
  findings changed since. A block restricts as well, because old chunks may still be served.
- A rescan stores nothing when the document was indexed again or its policies changed since it
  was read; it then queues the document again.
- Not done: `source_provenance._active_chunk_pairs` does not require an indexed document. While a
  document is reindexed its old chunks are served; requiring `indexed` would hide them, also with
  the flags off.
- Migration `20261220_0010` counts the tries of the document a rescan works on.
- With `CHAT_HISTORY_MODE=condense`, turns that cite a restricted document are left out, and the
  session summary is neither used nor extended while an older turn cites one.

### R19-07 - Checks before content leaves Rudix

- `outbound_guard.check` is the checkpoint and `outbound_points.py` has one function per exit.
  `tests/test_ai_outbound_exits_r19_07.py` reads the source and fails for a sender that asks
  nobody.
- Policies that look at history need `ai_security_monitoring`. The check also reads events that
  wait in the outbox, committed or not, in one statement with the position of the store, so
  nothing is missed or counted twice while the worker stores them.
- The content that was checked is the content that is sent. The digest of an approval is an HMAC
  with `APP_AUTH_SECRET` over tool, organization, run, and arguments; rotating that secret makes
  waiting approvals ask again.
- Decision: `require_approval` refuses where no agent run can wait.
- Decision: redaction is a threshold of `sensitive_output` (`redact_personal_data`), works with
  every action, and only where the text can change: bot answers, and chat answers when those are
  checked.
- External MCP tools that only read are checked too; one that took sensitive content along is
  recorded as `send`.
- Ids and decimal fractions in arguments are not searched, and the guard counts a card number only
  with a valid check digit. Document scans keep the DLP patterns unchanged.
- Failure (D28): `block` policies hold deliveries to the outside, everything else goes on with an
  audit row. When not even the policies can be read, deliveries are held.
- Decision: signing secrets of webhooks are stored under the key ring of 1.1.0 instead of staying
  unsigned. An imported or older webhook is unsigned until its secret is rotated.
- Migration `20261220_0008` seeds `sensitive_output`, disabled, for organizations with built-in
  policies.

### R19-08 - Insights

- Migration `20261220_0009`. The engine adds to the counts in the transaction that opens the
  issue or moves the topic cursor. The nightly recount replaces the last days under the same
  lock and leaves out events whose topics are not found yet, so nothing is counted twice.
- Issues count on the day they were opened, topics on the day of the activity. Only answers and
  outgoing content count for topics; the question and the retrieval of an answer carry the same
  topics.
- "No data": a day needs a marker, written by the engine when it works, or every hour for an
  organization with monitoring on and nothing waiting. An organization has markers from its
  first activity on.
- There is no agent entity, so "issues by agent" groups by who acted: `assistant`, `agent`, or
  `mcp` (`ai_security_issues.source`, fixed when the issue is opened).

### R19-09 - API

- The routes of the table exist. Added: `GET /ai-security/notice`, the `source` filter of the
  issue list, `GET, PUT /ai-security/settings`, and the read routes named under R19-01.
- The planned issue filter "agent" is the `source` filter, for the reason above.

### R19-10 - Frontend

- The area is `/protect`, not `/admin/...`: the role `security_admin` cannot open `/admin`. The
  permission `ai_security:view` decides, so custom roles work.
- Issues have filters but no text search. The API has none, and titles are fixed templates.
- A scan policy for connector sources cannot be created in the interface, because no route lists
  external sources by name. Such a policy can be edited and keeps its sources.
- `security_admin` may lack `collections:view`; the collection picker then shows the forbidden state.
- `useInfiniteList` passed `retry: undefined`, which replaced the rule of the query client. A refused
  list waited through three retries. Fixed for every paged list.
- `frontend/openapi.json` and the generated types do not hold these routes until the next export.

### R19-11 - Detection quality and performance

- Built before R19-10. Sessions are in `backend/tests/ai_replay/`; results, errors, tuning, and
  timings are in `V1_9_0_DETECTION_BASELINE.md`, and CI compares with the JSON file next to it.
- The two alerts on lag and on unchecked content were already added by R19-03 and R19-07.
- The cost metric adds the same estimate that the usage event holds.

### R19-12 - Tests, documentation, rollout

- `backend/tests/test_ai_routes_access_r19_12.py` takes every AI Protect route from the OpenAPI
  schema and checks strangers, roles, and ids of another organization, so a new route is covered or
  fails.
- `frontend/e2e/protect.spec.ts` covers triage, policy creation, findings, a reader, a member
  without permission, and the notice, against a mocked API. axe runs on the Protect pages.
- That uploads behave as before without a policy was already covered by the recorded results in
  `test_ai_scan_ingestion_r19_06.py`.
- Rollout, rollback, and the privacy notes are in `V1_9_0_ROLLOUT.md`. The record-only cycle in
  staging has not taken place.

### Known limits

- Topic thresholds are starting points. The replay set uses stand-in models, so nothing about their
  quality was measured.
- Answers given before a topic was blocked stay in the chat history and can be read there.
- Links made while the guard was off are not checked later; a chat link then shows no message from
  after the guard was switched on. The title of a shared session can still be changed.
- A document whose reindex failed or was held back keeps its old text searchable. Rescans cover it
  and can restrict it; only a successful ingestion lifts that. When a policy changes while a
  document is processed and that ingestion fails, no rescan starts for it by itself.
- A check looks at one run, session, or person, like the detectors, and at most at the newest 500
  waiting outbox rows.
- An imported detector whose configuration is not valid is switched off.
- Events are ordered by when they were stored. A read that commits after the send that used it
  is not evaluated again.
- A subject is one run, one session, or one user. Reading in one session and sending from another
  is not seen by `cross_scope_exposure` or `broad_sharing`.
- A detector that is skipped because of its own error does not look at those events again.
- Precision and recall come from a small synthetic set and will differ in real organizations; the
  known errors are in `V1_9_0_DETECTION_BASELINE.md`.
