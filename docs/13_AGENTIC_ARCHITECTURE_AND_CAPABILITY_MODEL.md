# 13. Agentic Architecture and Capability Model

## Objective

Define the Rudix agent runtime shape before exposing autonomous workflows:

- capability model and tool boundaries
- state model for agent runs and tool calls
- read-only vs side-effect policy
- budgets, redaction, and safe error behavior
- MCP separation while sharing reusable domain internals

This document describes architecture and guardrails. It does not require MCP at runtime for core API flows.

## Architecture Overview

```mermaid
flowchart LR
  A[Frontend Agent UI] --> B[Agent Run API]
  B --> C[Agent Orchestrator]
  C --> D[Tool Registry]
  D --> E[Domain Services]
  E --> F[(PostgreSQL)]
  E --> G[(Qdrant)]
  E --> H[(Object storage)]
  E --> I[(Redis/RabbitMQ)]
  C --> J[Audit + Structured Logs]

  K[MCP Adapter Layer] --> D
  K -. no direct DB/queue access .-> E
```

## Agents and automations

An automation (`docs/roadmap/AGENT_AUTOMATIONS_PLAN.md`) is not an agent run. Its steps are code (a
recipe), no model chooses tools, and it only reads. It uses its own tables and the chat pipeline,
not the tool registry, and it has no side effects besides a notice or e-mail to its owner.

## Core Concepts

### ToolSpec

`ToolSpec` defines:

- name, capability label, and description
- effect policy (`read_only` or `side_effect`)
- required roles
- organization scope requirement
- allowed surfaces (`api`, `mcp`)
- budget limits and redaction policy

### ToolCall

`ToolCall` includes:

- run ID and call ID
- tool name
- organization and user context
- arguments payload
- requested effect policy (optional)
- idempotency key (required for side-effect tools)

### ToolResult

`ToolResult` includes:

- success/failure outcome
- redacted output payload
- safe error object with code, message, request ID, retryability
- optional latency

## Capability Model

Initial capability map for existing Rudix internals:

| Capability                        | Candidate tool                                                    | Effect    | Surfaces |
| --------------------------------- | ----------------------------------------------------------------- | --------- | -------- |
| Document read                     | `documents.list`, `documents.get`, `documents.chunks.list`        | read_only | api, mcp |
| Document intelligence (read-only) | `search_documents`, `get_document_detail`, `list_document_chunks` | read_only | api, mcp |
| Grounded read-only reasoning      | `answer_from_context`, `summarize_document`, `compare_documents`  | read_only | api, mcp |
| Document relations (1.4.0)        | `get_related_documents`, `explain_relation`                       | read_only | api, mcp |

MCP public naming may expose aliases for client ergonomics while keeping the
same internal ToolSpec boundaries. Current MCP aliases:

- `ask_documents` -> `answer_from_context`
- `get_document_chunks` -> `list_document_chunks`
- `summarize` -> `summarize_document`
- `compare` -> `compare_documents`
  | Chat retrieval/answer | `chat.answer` | side_effect | api |
  | Evaluation execution | `evaluations.run` | side_effect | api |
  | Pipeline observability | `pipeline.runs.get` | read_only | api, mcp |
  | Document lifecycle mutation | `documents.reindex`, `documents.delete` | side_effect | api |

## Read-only vs Side-effect Policy

1. Read-only tools may be exposed on API and MCP surfaces.
2. Side-effect tools remain API-only by default.
3. Side-effect calls require:
   - idempotency key
   - explicit authorization check
   - org-scope check
4. Side-effect retries must respect safe retry semantics and mutation idempotency.

## State Model

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> planning
  planning --> running
  running --> waiting_approval
  running --> completed
  running --> failed
  queued --> cancelled
  planning --> cancelled
  running --> cancelled
  waiting_approval --> cancelled
  waiting_approval --> queued: approved
  running --> queued: lease expired (reaper)
  running --> failed: worker_lost / principal_revoked
```

Inline mode (`AGENT_RUN_EXECUTION=inline`, the default) moves through `planning` and
`running` inside `POST /agent/runs`. Worker mode (R06-13) starts at `queued`; a task takes
the run's lease and moves it to `running`. A run is `running` only while a task holds the
lease (`lease_owner`, `lease_expires_at`); on exit the lease is cleared and the run is
`completed`, `failed`, `cancelled`, or `waiting_approval`. An approval puts a waiting run
back to `queued` in both modes, and a worker continues it; the reaper puts a run whose lease expired back to `queued`
(`resume_count + 1`) or fails it with `worker_lost` after `AGENT_RUN_MAX_RESUMES`.

## Worker Execution (R06-13)

With `AGENT_RUN_EXECUTION=worker`:

1. `POST /agent/runs` validates the request and checks the `agent_runs` quota as inline mode
   does, creates the run as `queued` with `request_snapshot` (the validated
   `AgentRuntimeRequest`, plus user, organisation, and roles at submission for audit only),
   records the quota, writes an outbox row for `agents.run.execute` (dedupe key: the run id)
   in the same transaction, commits, publishes, and returns `201` with `status: queued`.
2. `agents.run.execute(run_id, organization_id)` (`app/workers/agent_tasks.py`, body in
   `app/application/agents/worker_execution.py`) binds the tenant, raises `tenant_mismatch`
   for another organisation's run, and takes the lease with one conditional `UPDATE`
   (`queued`, or `running` with an expired lease or the same task id as owner).
3. The principal is rebuilt from the database: active user, current membership and role in
   the run's organisation, and a role every planned tool's `required_roles` accepts.
   Otherwise the run fails with `principal_revoked`.
4. `AgentRuntime.execute_queued` plans the run (no planning step yet) or resumes it: the
   plan is read from the planning step, completed steps are replayed into the runtime state
   and never executed again, and the loop continues at the first sequence without a
   completed step, reusing a step row a previous task left running or waiting.
5. Every step commits and renews the lease three times: when its row is running, after the
   tool call returns, and when it ends. A side-effect tool's idempotency key
   (`{run_id}:{sequence}:{tool}`) is stable across resumes; before running a side-effect
   tool the executor looks up a `succeeded` call with the same key
   (`idx_agent_tool_calls_run_idem`) and returns its stored result instead, after the role,
   organisation, and payload-budget checks. A side effect therefore runs once even when the
   worker dies right after it.
6. Authorization (`required_roles`, `principal.organization_id == call.organization_id`),
   payload and output budgets, redaction, and safe errors stay inside the executor path,
   exactly as inline. The runtime budget spans the whole run (earlier tasks' step durations
   count). Unexpected exceptions fail the run with `internal_error`; raw exceptions never
   reach results.
7. Beat task `agents.runs.reap` (every 60 s, maintenance session, `FOR UPDATE SKIP LOCKED`)
   re-queues running runs whose lease expired and fails them with `worker_lost` after
   `AGENT_RUN_MAX_RESUMES` (3).
8. Cancellation: `POST /agent/runs/{run_id}/cancel` is one conditional `UPDATE` (only a run
   that is not terminal), and a worker checks, under `FOR UPDATE`, that no cancel was
   committed before every commit that changes the run's status. A cancel that arrives
   while the last step finishes therefore wins: the worker drops its uncommitted writes
   (outcome, usage event, audit), clears the lease, and emits `agent.run.cancelled`. A run
   that completed first answers the cancel with `409 run_already_terminal`. The final
   commit also renews the lease first, so a task whose run was taken over never commits
   its outcome. The result event of a worker run is emitted only after its final commit.

Runtime modules: `runtime.py` (facade: `execute`, `execute_queued`, `fail_queued`),
`runtime_context.py` (state, budgets), `runtime_plan.py` (plan, arguments, observation),
`runtime_outcome.py` (complete, fail, cancel, usage event, audits), `runtime_steps.py`
(the step loop), `runtime_start.py` (preparation and planning step), `runtime_resume.py`
(resume). Settings: `AGENT_RUN_EXECUTION`, `CELERY_QUEUE_AGENTS`, `AGENT_RUN_LEASE_SECONDS`,
`AGENT_RUN_MAX_RESUMES`, `AGENT_RUN_REAP_INTERVAL_SECONDS`, `AGENT_RUN_REAP_BATCH_SIZE`.

### Time limits of tools

A tool call may take `AGENT_TOOL_TIMEOUT_MS`. Tools that wait for a chat model
(`MODEL_TOOL_NAMES`: `answer_from_context`, `summarize_document`, `compare_documents`,
`chat.answer`) get `AGENT_MODEL_TOOL_TIMEOUT_MS`, or `AGENT_TOOL_TIMEOUT_MS` when that is higher.
An organization's override can lower either limit, never raise it. The default runtime budget of a
run is at least the model tool limit.

### Choosing documents in a plan run

A `plan` run without `document_ids` starts with `search_documents` and the task's `question`
(`document_relevance.py`): documents are ranked by their best matching passage over everything the
person may read, not by date, and the best 10 are used (`summarize_document` takes the best one).
Members search only their readable documents; above `GRAPH_RELATION_READABLE_MAX_DOCUMENTS`
documents the organization is searched as a whole. Every hit is checked for `view` and `cite`
again. `document_query` narrows the search when it matches file names and is ignored otherwise.
The question is embedded once, one tool call makes at most three vector searches, and its tokens
count toward the run. Without any match the most recent documents are used. The model of a
`tool_loop` run and MCP clients do not see the `question` argument.

### Workflow runs

A request with a `workflow_type` runs a fixed workflow
(`app/domains/agents/services/workflows/`). No model chooses steps or tools, whatever
`AGENT_RUNTIME_MODE` says, and the run always goes to the worker.

| Step | Tool | What it does | Model call |
|---|---|---|---|
| `discover_documents` | `search_documents` | Only without chosen documents and sources | no |
| `read_documents` | `workflow_read_documents` | Finds the best passages of every document | embedding only |
| `draft_sections` | `workflow_draft_sections` | Writes all sections of the report | one |
| `check_sources` | `workflow_check_sources` | Keeps what a source supports | none, or one per section with the answer verifier on |
| `build_report` | `workflow_build_report` | One numbering of sources for the report | no |

- Kinds of task are data (`definitions.py`): sections, their instructions, a search hint, and
  the number of documents needed (two for `policy_comparison`).
- Accuracy: the report is written from the original passages, never from summaries. Every
  sentence is linked to its passage as in chat. A line that no passage supports is taken out
  (`sourced_lines.py`) and counted in `report.removed`. A section without a supported line is
  marked as not found.
- Tokens: passages are sent once for the whole report. At most
  `AGENT_WORKFLOW_MAX_DOCUMENTS` (10) documents and about `AGENT_WORKFLOW_MAX_PASSAGES` (24)
  passages are read; a passage that matches less than half as well as the best one of its
  document is left out, except for the first two.
- Sources: a chosen collection or connector without a readable document ends the run with
  `validation_failed`. The run never looks elsewhere instead.
- Trying again: a failed run goes on at the step that failed and does not repeat, or pay for,
  finished steps (`app/application/agents/run_retry.py`; at most three times, only by the
  person who started it). Budget, guard, and validation errors are final.
- Between steps only chunk IDs and scores are handed on. Text is loaded again by ID, with the
  access of that moment.

The four workflow tools are read-only and API-only; the tool loop, chat, and MCP do not see
them.

### Run retention

Owners and admins set `retain_days` with `PATCH /admin/trace-retention`. Once an organization has
saved a policy, the daily task `agents.traces.purge` deletes its finished runs that ended longer
ago, with everything that belongs to them, so they leave the run list, traces, and share links.
Without a saved policy (`is_default` in `GET /admin/trace-retention`) nothing is deleted. See
`docs/06_DATABASE_SCHEMA.md` for the batch settings.

### Run access

`app/application/agents/run_access.py` holds the one owner rule of agent runs: own runs, all
runs of the organisation for owner and admin, otherwise `404`. Every `/agent/runs/{run_id}`
route loads its run through `visible_run_or_404`; a new route must do the same. The run list
returns the caller's own runs, realtime events go to the starter, owners and admins, and the
approval queue and decisions are for owners and admins.

### Run stream

`GET /agent/runs/{run_id}/stream` sends Server-Sent Events in the 0.5.0 framing
(`id`/`event`/`data`): `agent.run.status`, `agent.step.started`, `agent.step.completed`,
`agent.run.waiting_approval`, and the terminal `agent.run.completed`, `agent.run.failed`,
`agent.run.cancelled`. The runtime (both modes) appends every event to a Redis list
(`AGENT_STREAM_BUFFER_TTL_SECONDS`) and publishes it on a channel keyed by organisation and
run; ids come from a per-run counter, so they increase across worker tasks. The endpoint
replays from `Last-Event-ID`, follows the channel, and ends after a terminal event. Without
Redis it polls `agent_runs` and `agent_steps` every `AGENT_STREAM_POLL_INTERVAL_MS`.
Payloads carry ids, statuses, tool names, counts, and safe error codes only (see
`docs/07_API_DESIGN.md`).

## Persistence and Trace Schema (F99)

Agent execution traces are persisted in organization-scoped tables:

- `agent_runs`
- `agent_steps`
- `agent_tool_calls`
- `agent_approvals`

Design constraints:

1. Every table carries `organization_id` and must be queried with org-scoped filters.
2. Status fields are constrained with explicit allowed values.
3. Inputs/outputs/errors are stored as sanitized JSON payloads only.
4. Idempotency keys are not stored in plaintext for tool calls (hashed at persistence boundary).
5. Indexes support common audit/ops reads:
   - organization + status
   - organization + user + created time
   - run + sequence/status

## Security and Threat Model

### Enforced Controls

- org isolation at tool-call authorization (`principal.organization_id == call.organization_id`)
- role checks per `ToolSpec.required_roles`, or the organization's `required_roles` override
  (1.3.0, R13-05: the executor applies every F173 override field on every surface)
- the call's user is the principal's, the tool is open on the call's surface, and side-effect
  tools never run through MCP (1.3.0, R13-05)
- per-document authorization in the document tools (1.0.0, C1): `search_documents`,
  `get_document_detail`, `list_document_chunks`, `summarize_document`, `answer_from_context`,
  and `compare_documents` (and so the MCP tools and resources built on them) run the same
  policy evaluation as the HTTP routes (`Action.list`, `Action.view`, and `Action.cite` for
  the grounded tools; `app/domains/agents/services/document_access.py`). A document the
  caller may not see fails exactly like a missing one (`authorization_failed`); for members,
  `search_documents.total` counts the visible rows of the page, as `GET /documents` does,
  and `search_documents.has_more` (from the unfiltered page) tells callers and the MCP
  resources whether to fetch the next offset. A grounded call without `document_ids` searches
  the organisation and drops every retrieved chunk the caller may not `cite` before the
  prompt. Owners and admins bypass it (policy-engine rule 5).
- no raw secret/token/document content in error/log payloads
- explicit redaction of sensitive keys and content-bearing fields

### Threats and Mitigations

| Threat                               | Mitigation                                                   |
| ------------------------------------ | ------------------------------------------------------------ |
| Cross-organization data access       | organization-scoped authorization gate before tool execution |
| Privilege escalation via tool misuse | role-gated `ToolSpec` checks                                 |
| Secret leakage in errors/logs        | metadata sanitization + explicit key redaction               |
| Unsafe replay of mutations           | required idempotency keys for side-effect tools              |
| Resource abuse                       | per-tool budgets (calls, payload sizes, timeout, retries)    |

## Budgets and Safe Errors

Per-tool budget controls:

- max calls per run
- max input bytes (measured on the arguments the handler receives, and on the redacted copy,
  whichever is larger; before 1.0.0 only the redacted copy was measured, where content keys
  such as `question` are a placeholder)
- max output bytes
- timeout (ms)
- retry attempts

Validation and execution errors must return safe errors only:

- `validation_failed`
- `authorization_failed`
- `approval_required`
- `budget_exceeded`
- `tool_unavailable`
- `internal_error`

Safe errors may contain a request ID and sanitized details, but never secrets or raw protected content.

## Human Approval and Safety Guardrails (F105)

### Approval Flow

1. Tools marked `approval_required=true` cannot execute without an approved `AgentApproval` record.
2. If a required approval is missing, the executor creates a `pending` approval and returns a safe `approval_required` error.
3. Runtime transitions run/step to `waiting_approval` and exposes pending approval metadata through run detail.
4. Owners/admins decide pending approvals via:
   - `POST /api/v1/agent/runs/{run_id}/approvals/{approval_id}/decision`
   - body: `{ "status": "approved" | "rejected", "reason"?: "...", "decision_payload"?: { ... } }`
5. Approval request/decision events are audit logged:
   - `agent.approval.requested`
   - `agent.approval.approved`
   - `agent.approval.rejected`
6. Resume (R06-13): approving a `waiting_approval` run moves it back to `queued` and writes an outbox row for `agents.run.resume` (dedupe key: the approval id)
   in the decision's transaction. The resume task checks the approval is `approved`, adds it
   to the snapshot's `approval_ids` under its tool name, takes the lease, and continues the
   run from the waiting step; the executor's approval check then passes. An inline run stores its request only when it
   pauses and continues the same way, in a worker. A waiting run that cannot continue (paused
   by an earlier release, or an approval that names no tool) fails with `run_not_resumable`.
   Rejected and expired approvals fail the run in both modes.

### Prompt-Injection Defenses

Runtime applies a heuristic request guard before planning/execution:

- blocks known instruction-override patterns in objective/question/query
- returns safe `prompt_injection_blocked` runtime error without echoing raw malicious prompt text

### Document-Sourced Instruction Blocking

When observing document search output, runtime only consumes validated UUID document IDs and indexed status for downstream selection.
Instruction-like document payload text is treated as untrusted signal and never used as executable tool directives.

## MCP Separation Model

Worker execution (R06-13) changes no `ToolSpec.surfaces` and no MCP adapter: the MCP tool
list is the same before and after (`tests/test_agent_runtime_split_compat.py`), and
side-effect tools stay API-only. MCP tool calls run without a database session, so the
idempotency reuse of side-effect calls never applies to them.

Diagrams for standard MCP host/client/server components, Rudix module mapping,
tool/resource/prompt sequences, and deployment modes are in
[15_MCP_SERVER_DEPLOYMENT_MODE.md](./15_MCP_SERVER_DEPLOYMENT_MODE.md)
(reference: [MCP Architecture and Components](https://chatgpt.com/share/6a117df8-0808-83eb-9e15-78dff162d648)).

MCP is an adapter surface, not the core execution boundary:

1. Core agent contracts (`ToolSpec`, `ToolCall`, `ToolResult`) live in backend domain code.
2. API runtime and MCP adapters both call the same domain services and policy checks.
3. MCP tools do not bypass authz, org isolation, budget checks, or redaction.
4. MCP exposure is configured per-tool via `ToolSpec.surfaces`.

### MCP Prompt Template Layer (F111)

MCP prompt templates are a separate surface that provides reusable,
provider-neutral workflow instructions for common grounded tasks:

- grounded Q&A
- summarization
- comparison
- obligations/action-item extraction
- evidence lookup

Prompt templates are not executable tools by themselves. They:

1. accept validated, typed parameters (query/document_ids/style/format)
2. require MCP authentication, organization context, capability checks, and rate limits
3. guide clients to call safe read-only MCP tools/resources
4. avoid exposing tokens, raw protected document text, or secret values

This keeps prompt ergonomics high while preserving the same security and policy
boundaries used for MCP tool execution.

## Internal Execution Contract (F100)

Rudix uses one internal tool layer for both agent runtime and MCP adapters:

1. `ToolRegistry` is the allowlist boundary. Unknown tools are rejected as unavailable.
2. `AgentToolExecutor` is the execution boundary and enforces:
   - per-tool authorization and org isolation
   - approval requirement for tools marked `approval_required=true`
   - call budget limits (`max_calls_per_run`, payload size, timeout)
   - structured `ToolResult` success/failure output
3. Execution wrappers include timeout handling, safe error mapping, and audit events.
4. Side-effect tools must include idempotency keys; selected side-effect tools can additionally require approval IDs.
5. Persisted tool-call traces store sanitized payloads and hashed idempotency keys only.

### External MCP client connector (F112)

Rudix can optionally register approved tools from external MCP servers into the
same internal `ToolRegistry` used by agent runtime:

1. Server registry is environment-driven (`MCP_EXTERNAL_SERVERS`) and disabled by default.
2. Only `allow_tools` entries are exposed; non-allowlisted remote tools are ignored.
3. Tool policy is explicit:
   - names in `read_only_tools` map to `read_only`
   - all other allowlisted tools map to `side_effect`
4. Side-effect external tools require approval by default
   (`approval_required_for_side_effect=true`).
5. External discovery schema drift fails safely:
   - broken servers are skipped
   - agent runtime continues with internal tools only
6. External call traces are logged as sanitized operational events
   (`agent.external_mcp.*`) without raw tokens or protected text.

### Admin governance control plane (F113)

Rudix exposes an organization-scoped admin control plane for agent/MCP policy:

1. `GET /api/v1/admin/governance` returns:
   - effective org policy (agentic mode, MCP exposure, allowlisted tools, budgets)
   - external MCP server metadata (secret references only)
   - MCP endpoint status snapshot from deployment settings
   - policy warnings and tool catalog metadata
2. `PATCH /api/v1/admin/governance` updates policy under `owner|admin` guardrails.
3. Side-effect tools require explicit warning acknowledgment in update requests.
4. All policy mutations emit sanitized audit events:
   - `action=admin.governance.policy.updated`
   - no raw credentials/tokens in metadata.
5. Policy APIs are organization-scoped and follow safe 403/404 boundaries for unauthorized/cross-org access.

## Planner/Executor Loop (F102)

`AgentRuntime` implements a persisted plan-act-observe loop:

1. Resolve the active organization `agent_planning` prompt template version.
2. Create `agent_runs` row in `planning` state with runtime budgets and `prompt_template_version_id`.
3. Build a typed tool plan (`PlannedToolSelection`) from objective and mode.
4. Persist planning step and transition run to `running`.
5. For each planned step:
   - enforce runtime and budget constraints (steps/runtime/tool calls/tokens/cost)
   - check cancellation signal and persisted cancellation status
   - execute tool via `AgentToolExecutor`
   - persist step outcome (`completed` or `failed`) with sanitized outputs/metrics
   - accumulate usage/cost from structured tool debug usage fields
6. Complete run with final outcome (answer + citations + confidence) or fail/cancel with safe error payload.

This loop reuses the same org authorization, redaction, and audit boundaries as the tool executor.
In worker mode the same loop runs in `agents.run.execute`, committing after every step and
resuming after the last completed one (see Worker Execution).

## Tool-Calling Loop (1.3.0, R13-01)

`AGENT_RUNTIME_MODE` picks the engine of a run: `plan` (the fixed keyword plan above, the
default) or `tool_loop`, where the organization's `agentic` model chooses tools through
native tool calling (`app/domains/agents/services/tool_loop.py`, `AgentToolLoop.run`).
A run falls back to `plan` when the `agentic` profile's provider has no native tools (the
`local` adapter today) or no loop tool is open to the principal; the run's observations
record `runtime_engine` and `runtime_engine_fallback`.

Tool set (R13-02). Before the loop, `tool_selector.py` picks 3 to 6 tools deterministically
(no model call) from the loop tools, the read-only API tools with an input schema
(`tool_input_schemas.py`: `answer_from_context`, `compare_documents`, `get_document_detail`,
`get_document_outline`, `list_document_chunks`, `list_documents`, `read_chunks`,
`search_documents`, `summarize_document`). The set never changes during the run, because a
change would invalidate the provider's prompt cache.

1. Question class: the request's `mode` when it is `compare` or `summarize`; otherwise the
   R12-07 question classifier: a comparison signal or two or more scoped documents is
   `compare`, a `complex` question is `research`, anything else `lookup`.
2. Candidates in the class's priority order (`CLASS_PRIORITIES`); the class's grounded tool
   leads (`answer_from_context` for `lookup` and `research`, `summarize_document`,
   `compare_documents`).
3. A candidate is left out, with a reason code, when it has no handler or schema
   (`unavailable`), is not read-only (`side_effect`), is not open on the surface (`surface`),
   none of the principal's roles may call it (`role`), the organization disabled it in the
   agent tool policy (`org_disabled`, F173 overrides, cached per organization), its feature
   flag is off (`feature_flag`; no loop tool has one yet), the scope rules it out (`scope`:
   `search_documents` and `list_documents` when documents are scoped,
   `get_document_detail` when none are), or its serialized specification exceeds
   `AGENT_TOOL_SPEC_MAX_TOKENS` (`spec_budget`, default 250, characters / 4).
4. The first 6 survivors are kept; with fewer than 3, other eligible loop tools fill the set
   in name order. Eligible tools left out are `not_selected`.

The planning step (sequence 0) stores the tool names, provider, model, `question_class`, and
`excluded_tools` (tool name to reason code; never question text) instead of a plan. With no
tool left the run falls back to `plan` (`no_tools_available`). Side-effect tools are never
offered.

Tool specifications. `ToolSpec.model_description` is the one sentence a model sees (written
to the budget: name, one sentence, parameters with enums); `ToolSpec.description` stays the
longer text for documentation, the admin catalogue, and MCP. `ToolSpec.result_summary_schema`
describes the compact result each loop tool returns (IDs, titles, summaries, scores first),
the contract for later result shaping and history compaction (R13-03). The texts live in
`tool_model_texts.py`. The static prefix (system rules, then the tools sorted by name) is
`serialize_prefix` in `tool_loop_setup.py`; `tests/snapshots/agent_tool_loop_prefix.json`
and the expected cache key in `tests/test_agent_tool_specs.py` fail on any change to it,
because a change resets provider prompt caches. A second test holds every loop tool's
specification within `AGENT_TOOL_SPEC_MAX_TOKENS`.

Navigation tools (R13-02, read-only, API only; MCP exposure is unchanged):

- `list_documents`: accessible documents page by page (`limit` up to 50, `offset`, optional
  `status`): ID, filename, file type, status, page count, `updated_at`, plus `has_more` and
  `next_offset`. Documents being deleted or deleted (`delete_requested`, `deleting`,
  `deleted`) are never listed and are not valid `status` values. Members get the `list`
  policy filter, as `GET /documents`, and no `total` (an organization-wide count would
  reveal documents they may not list); admins and owners also get `total`. `has_more` and
  `next_offset` follow the organization-wide page before the policy filter, as
  `search_documents` and `GET /documents` do, so a member's page can hold fewer rows than
  `limit` (even none) while `has_more` is true; paging over authorized rows only is left to
  a later package.
- `get_document_outline`: one indexed document's sections in order (grouped by
  `section_path`, or by page when the document has none), each with its title, page range,
  chunk count, and first chunk ID; no chunk text. `view` policy; a denied, foreign, or
  non-indexed document is `authorization_failed`, as if missing, so every chunk ID it
  offers is readable with `read_chunks` (for a principal who may also `cite`). Section
  titles come from the document's headings: like `list_document_chunks` previews, they are
  shown with `view` rights, while chunk text needs `cite`.
- `read_chunks`: the text of up to 10 chunks by ID under `passage`, capped per call by
  `AGENT_READ_CHUNKS_MAX_TOKENS` (default 2000, characters / 4; a cut passage ends with `…`
  and `truncated: true`; readable chunks left once the cap is used up are listed in
  `deferred_chunk_ids`, in request order, to ask for again in a new call). Only chunks of indexed documents in an active index version that
  the principal may `cite`; any other ID (missing, another organization, not indexed,
  denied) is listed in `unavailable_chunk_ids` without saying why. Passages are stored with
  the run; trace redaction (shared traces, `redact_raw_content`) removes them at any depth.

Document relation tools (1.4.0, R14-09; read-only, surfaces `api` and `mcp`, capability
`documents.read`):

- `get_related_documents`: documents related to one document in the relationship graph, one
  compact row each (`document_id`, `filename`, `file_type`, `relation_type`, `reason`,
  `direction`, `confidence`, `score`, and `anchor` cut to 120 characters when present), paged
  with `limit` (1 to 20, default 10), `offset` (0 to 200), `has_more` and `next_offset`;
  optional `types` filter (document relation types only).
- `explain_relation`: the shortest relation path between two documents (`max_hops` 1 to 3)
  with one step per hop (`from_document_id`, `to_document_id`, `relation_type`, `reason`,
  `confidence`) and the file names of the documents on it; `found=false` when there is none.
- Both need the `graph:view` permission (resolved as `require_permission` resolves it, also
  for API keys) and view access to the given documents under the policy engine; the traversal
  only reaches documents the caller may view (docs/21). They return identifiers, file names,
  codes and scores, never chunk text. A disabled or unreadable graph is `tool_unavailable`
  (new safe error code, retryable; the cause is never returned).
- Selection: offered only when document relations are on (`DOCUMENT_RELATIONS_ENABLED`, no Neo4j
  needed) and the `graph_rag` feature flag is on for the organization (otherwise excluded as `unavailable`); `lookup` and `research` questions
  rank `get_related_documents`, `compare` ranks `explain_relation`. The organization-resolved
  `graph_rag` flag affects only this loop selection: MCP calls and direct API tool executions
  check that document relations are on (as the R14-08 relation REST routes do), plus the permission
  and access rules above. Adding them changed the
  `tool_loop` static prefix once (snapshot updated).
- MCP: both are public MCP tools when the graph is enabled (`tool_catalog.py`); they run the
  same executor, policy, budget and redaction as the API surface.

Compact results, truncation, and compaction (R13-03):

- Paged results (`search_documents`, `list_document_chunks`, `list_documents`) put IDs and
  paging first and carry `has_more` and `next_offset`.
- A listing or navigation tool (`ToolSpec.truncatable_output`: `search_documents`,
  `list_documents`, `list_document_chunks`, `get_document_outline`, `read_chunks`,
  `documents.list`, `documents.chunks.list`) whose output is over `max_output_bytes` is
  shortened instead of rejected, after redaction (so redacted values stay redacted): the largest list loses its tail, then long top-level
  strings are cut. The output gains `truncation` with `truncated: true`, `omitted_items`,
  `omitted_ids` (up to 20 chunk or document IDs of dropped items, to fetch by ID), and
  `continuation` (`{"argument": "offset", "value": N}`) for a page with an `offset`. An
  output that cannot be shortened under the budget is still `budget_exceeded`. On a cut
  page `next_offset` is rewritten to the continuation value and `has_more` is set to true.
  Grounded-answer tools (`answer_from_context`, `summarize_document`, `compare_documents`) are
  not truncatable: an answer is never cut away from its citations, so they keep
  `budget_exceeded`. The `documents.list` and `documents.chunks` MCP resources share the
  executor, so a cut page reaches them too: they pass on `next_offset` (and `has_more` for
  chunks) and the `truncation` block so a client paging by offset does not skip dropped
  items. For a member, whose list pages are filtered by policy after fetching, a cut page's
  `next_offset` may repeat rows already seen but never skips one. Bare ID lists such as
  `deferred_chunk_ids` report their dropped IDs in `omitted_ids`.
- History compaction: before each model call, all but the newest
  `AGENT_HISTORY_KEEP_RECENT_RESULTS` (4) tool results are replaced by a deterministic
  summary (scalar fields, list counts, and every chunk, document, and citation ID; free text
  is dropped and can be fetched again by ID). It is local to the model context: stored steps
  and the grounded output are unchanged, and a summary is never summarized again. No model
  (`utility`) call is used. Trade-off: a message is rewritten when it moves past the keep
  window, so the prompt prefix changes once per step after that point and provider prompt
  caching only covers the stable prefix before the rewritten message.
- History breakpoint: `AGENT_HISTORY_CACHE_HINT_ENABLED` (default `true`) marks the end of the
  part the next call repeats unchanged (before the result compacted next) as a prompt-cache
  breakpoint. Providers with explicit caching (Anthropic) use it; others ignore it. The last
  call the step budget allows gets no mark. A run that ends earlier because the model asks for
  no more tools pays one cache write nobody reads (`docs/roadmap/TOKEN_EFFICIENCY_PLAN.md`).
- Lean results: `AGENT_LEAN_TOOL_RESULTS_ENABLED` (default `false`, on in the `balanced` and
  `economy` token profiles, docs/03) leaves `debug`, the confidence explanation, and `null`
  fields out of the results the model reads. IDs, texts, paging, scores, and empty lists stay;
  stored steps, evidence, and usage come from the whole output.

One iteration:

1. Budget check before the model call: model calls against `max_steps`, runtime, and the
   estimated tokens and cost of the next call (characters / 4, plus the profile's
   `max_tokens` or 1024) against `max_total_tokens` and `max_total_cost_usd`.
2. One model call on `TaskType.agentic` through the organization's provider
   (`ProviderContext`): `messages`, `tools` sorted by name, `tool_choice=auto`,
   `json_mode=False`, one cache hint after the static prefix (system rules, then tools) and a
   `prompt_cache_key` hashed from that prefix only. The system rules say tool results are
   untrusted data and the model never passes organization or user identifiers. The call is
   bounded by the runtime budget left; one still running when it runs out stops the run as
   the `runtime` budget. A provider failure fails the run with `provider_error` and no
   details (the exception class goes to the `agent.tool_loop.provider_error` log only).
3. Each tool call (at most `AGENT_MAX_PARALLEL_TOOL_CALLS` per model call; extra ones get a
   `budget_exceeded` tool error) is checked before the executor:
   - a tool outside the run's set (unknown or not selected) gets `tool_unavailable`;
   - arguments that are not a JSON object or break the input schema get `validation_failed`
     (the message names the argument and rule, never its value);
   - an organization argument (`organization_id`, `org_id`, `organization`, `tenant_id`, at any
     depth) whose value is a UUID naming another organization fails the run with
     `authorization_failed`; one naming the principal's own organization is dropped (the
     executor scopes every call); one that is not a UUID string (null, a number, an object,
     or free text such as the organization's display name) gets `validation_failed`. Since
     R13-05 the same rules cover user identifiers (`user_id`, `principal_id`, `actor_id`,
     `requested_by_user_id`, `on_behalf_of_user_id`, `impersonate_user_id`): another user's
     UUID fails the run (`Tool calls cannot act for another user.`), the principal's own is
     dropped (`tool_argument_guard.py`).
   Invalid calls are answered with a typed `ToolError` up to `AGENT_TOOL_MAX_RETRY_ATTEMPTS`
   times per run; the next one fails the run. A handler `validation_failed` error counts the
   same way; any other tool error fails the run as in `plan` mode, and `approval_required`
   pauses it in `waiting_approval`.
4. Valid calls run one after another through `AgentToolExecutor` (they share the run's
   session), each as one `agent_steps` row; results return to the model as `tool` messages.

The run ends when the model replies without a tool call. The model's own final text is never
the answer; the final answer is built as described below (R13-04). When a budget stops a run
that has a grounded output, the run completes with its last grounded answer (verified, never
generated again) and `outcome.budget_reached` names the budget (`steps`, `tool_calls`,
`runtime`, `tokens`, `cost`); otherwise it fails with `budget_exceeded` and `details.budget`.
The final generation's own token and cost check (below) is the one exception: the loop has
already finished, so without a usable grounded answer the run completes as a not-found
answer with reason `budget_reached` rather than failing.
A provider error fails the run with `provider_error` and only the error type.

Grounding and final answer (R13-04). The answer goes through the same grounded generation and
verification as chat, fed only with the chunks the run retrieved:

- Evidence (`tool_loop_evidence.py`): the chunk IDs cited by the grounded tools
  (`answer_from_context`, `summarize_document`, `compare_documents`, with their retrieval
  scores) and the chunk IDs `read_chunks` returned, in the order the run found them. Only
  IDs and scores are kept; a resumed run rebuilds them from its completed steps' outputs.
- Chunk text is reloaded by ID (`tool_loop_answer.py`) under the run's organization, from
  active index versions of indexed documents the principal may `cite`; a chunk that is
  missing, in another organization, or no longer citable is dropped (fails closed), so no
  other organization's text can reach the prompt.
- One grounded tool answer and nothing else (every evidence chunk is one it cites): that
  answer is not generated again; its citations are validated against the reloaded chunks,
  then it is scored, verified, and post-checked. A budget stop takes the last grounded
  answer the same way. A tool answer whose model citations were all invalid (the tool then
  cites every chunk, `debug.citation_fallback_used`) is never kept as a final answer.
- More evidence (several grounded answers, `read_chunks` passages, or chunks cited by a
  not-found or fallback-citation tool answer): one new generation on the `agentic` profile
  answers the run's question from at most `AGENT_FINAL_ANSWER_MAX_CHUNKS` (default 12)
  evidence chunks.
- The new generation is checked against the run's token and cost caps before it starts
  (prompt estimated as the question plus `CHUNK_SIZE_TOKENS` per chunk, completion as the
  profile's `max_tokens` or 1024). When it would break a cap, the run becomes a budget stop
  (`outcome.budget_reached` is `tokens` or `cost`): the last grounded tool answer is verified,
  or the answer is not found with reason `budget_reached`. The verifier call on a kept tool
  answer is not estimated in advance.
- The final answer (`tool_loop_finish.py`) runs under the runtime budget left, and at least
  `AGENT_TOOL_TIMEOUT_MS` (so a run stopped by its runtime budget can still verify its last
  grounded answer). A final answer that outlives that bound fails the run with
  `budget_exceeded` and `details.budget` `runtime`; a provider's own timeout inside it is
  `final_answer_failed`.
- The shared path (`app/domains/chat/services/grounded_generation.py`, rules in
  `grounded_rules.py`, also used by the chat Generate and Verify stages): the answer prompt
  layout with untrusted-context boundaries, the R12-04 cache layout and key, R12-05 lean
  citation references, R12-06 repair on the repair profile; citation validation; confidence;
  the grounded-answer verifier (unsupported claims removed, strict mode refuses weak or
  conflicting support, or an answer without a verdict); the AI response policy post-check and disclaimer.
- An answer without a valid model citation (a fake or foreign chunk ID) becomes a not-found
  answer, so the loop never answers from model memory. No evidence is a not-found answer;
  a not-found tool answer stays not-found.
- Verification follows `FEATURE_ENABLE_GROUNDED_ANSWER_VERIFICATION` and the organization's
  AI response policy (which can force it on and set its mode); the RAG profile and plan stage
  gates of chat are not applied to agent runs, and freshness (stale sources) is not
  evaluated (the post-check sees no stale sources).
- The outcome keeps its shape; the stored output adds `grounding` (`source`: `tool_answer`
  or `final_generation`, a not-found `reason`, `invalid_citation_count`,
  `verification_failed`, `policy_blocked`, and `verification_degraded`, also
  in the log event `agent.tool_loop.final_answer`, when the verifier gave no verdict:
  `output_truncated`, `invalid_output`, or `call_failed`). The final generation's and
  verifier's tokens and cost are added to the run totals. A failed final generation fails the run with
  `final_answer_failed` and no details (the error class goes to the
  `agent.tool_loop.final_answer_failed` log only); a database error while the final answer
  reads chunks, policy, or profiles is rolled back to a savepoint first, so the failure is
  still recorded. `agent.tool_loop.final_answer` logs the source, counts, reason, and
  `budget_reached`, never text.
- The grounded tools themselves (also in `plan` runs and through MCP) now generate through
  the same path, so prompt layout, caching, and repair apply to them too; verification and
  the policy post-check run on the `tool_loop` final answer only.
  With `rerank` off they pass `rerank_score: null` for prompt chunks and citations, matching
  their confidence signals (before 1.3.0 they passed the retrieval candidate's score).

Budgets. `tool_loop` runs get default caps `AGENT_RUN_MAX_TOTAL_TOKENS` (200000) and
`AGENT_RUN_MAX_COST_USD` (1.00); a request may set lower ones. `plan` runs keep no token or
cost cap unless the request sets one. Token totals count every model call plus the usage the
grounded tools report; run observations add `model_calls` and `invalid_tool_calls`. The
running totals are written to `agent_runs.costs` after every model call, before its tool
calls run.

Worker resume. The conversation is never stored (it holds document text). A worker that
resumes a `tool_loop` run marks steps left `running`/`waiting_approval` as failed
(`interrupted`), restores counters, the last grounded output, and the evidence chunk IDs from
the completed steps, takes usage as the larger of the run's stored running totals and the completed steps'
metrics (so a model call whose step was interrupted still counts against the caps), and starts a new conversation after the highest sequence; loop tools are read-only, so
a repeated call is safe. A step waiting for an approval that was granted is the exception
(R13-05, below): its call runs again on the same step row before the first model call.

Guardrails and policy on every step (1.3.0, R13-05):

- Organization tool policy (F173). `AgentToolExecutor` applies the calling organization's
  override of the tool (`PUT /admin/agent-policy/tools/{name}`) on every call, whatever the
  surface (`plan` and `tool_loop` runs, MCP tools and resources): `enabled = false` refuses
  the call with `tool_unavailable` ("Tool is disabled by organization policy."),
  `required_roles` and `approval_required` replace the tool's own for read-only tools, and
  only tighten a side-effect tool's baseline: its approval cannot be turned off, and its
  roles can be narrowed but never widened (`effective_approval`, `effective_roles`; the
  write is refused with `422` and an override stored before is narrowed when applied). The
  budget fields replace its budget (calls per run, input and output bytes, timeout, retries), each capped
  at its deployment ceiling (`AGENT_TOOL_MAX_CALLS_PER_RUN`, `AGENT_TOOL_MAX_INPUT_BYTES`,
  `AGENT_TOOL_MAX_OUTPUT_BYTES`, `AGENT_TOOL_TIMEOUT_MS`, `AGENT_TOOL_MAX_RETRY_ATTEMPTS`):
  an override can lower a budget, never raise it above the environment limit. Before
  1.3.0 the executor applied none of them; only `tool_loop` selection and chat read
  `enabled`. The override is read for the principal's organization, never the call's, so
  another organization's policy is never consulted (the call is refused as
  cross-organization). Overrides come from `AgentToolPolicyRepository.overrides_cached`
  (namespace `chat_tool_policy`, one entry per organization, invalidated on any override
  write). MCP adapters have no request session and open one, bound to the calling
  organization before the query (the table is under strict row-level security); if that
  lookup fails, the error is logged and the tool's own
  specification applies (the same rule as the MCP trust guard; the tool handlers need the
  same database). `tool_loop` selection applies `required_roles` overrides too, so a tool the
  executor would refuse for the principal's role is not offered (`role`).
- Approvals bind to their tool. An approval authorizes only the tool named in its
  `request_payload.tool_name`; an approval without one (created by hand through
  `POST /agent-runs/{id}/approvals` with no `tool_name`) authorizes no tool call.
- `tool_loop` offers tools that need approval only with worker execution
  (`AGENT_RUN_EXECUTION=worker`). With the default `inline` execution, selection leaves out a
  tool that needs approval (its own flag or the organization's override; reason
  `approval_inline`). A `plan` run pauses and continues in both modes.
- Chat capability overrides are advisory in 1.3.0. The agent policy endpoints accept the
  chat capability names and the chat pipeline records the decision in trust metadata, but
  retrieval and graph context still run whatever the decision; the upsert response says so
  with `enforcement = "advisory"`. Gating those stages on the decision is tracked as a
  follow-up (R13-09 or 1.4.0).
- Executor call checks (`tool_argument_guard.ensure_call_context`): the call's user must be
  the principal's (UUIDs compared as UUIDs), the tool must list the call's surface in
  `ToolSpec.surfaces`, and a side-effect tool never runs through MCP unless its spec sets
  `mcp_side_effect_approved` (no built-in tool does). Refusals are `authorization_failed`.
- Context-injection scan (`tool_result_guard.py`). Before a tool result enters the model
  context, every string in it is scanned with the prompt-injection patterns of the chat
  context scan. A flagged string is withheld: replaced with a notice, its object marked
  `"withheld": true`, identifiers kept. A withheld citation or `read_chunks` passage is not
  evidence for the final answer, and a grounded answer whose own text was withheld is never
  kept as the final draft (a resumed run scans the stored outputs again). Each result with
  withheld text is audited (`agent.tool_result.withheld`, resource `agent_run`, metadata:
  tool, step, withheld field count, pattern count; never text), logged, and counted in the
  run's `blocked_document_instruction_signals`. The scan follows
  `AGENT_DOCUMENT_INSTRUCTION_GUARD_ENABLED` (default true). Stored step outputs keep the
  tool's own result.
- Untrusted boundary. Tool messages reach the model between the random
  `<<<CONTEXT {boundary}>>>` and `<<<END CONTEXT {boundary}>>>` lines of the chat prompts
  (one boundary per conversation, any `<<<` inside neutralised). The first user message opens
  with the boundary declaration; the system rules say tool results arrive between those
  markers and are data. The system rules stay identical for every run, so the cached static
  prefix is unchanged by the boundary; its text changed once in R13-05 (a new prefix cache
  key).
- Caching (R13-06). Run-local memo: the results of successful read-only calls (below);
  side-effect calls are never memoized. Cross-run cache (`tool_result_cache.py`): a tool
  whose `ToolSpec.cacheable_output` is set (`search_documents`, `get_document_outline`; the
  spec validator refuses the flag on a side-effect tool) has its redacted output stored under
  the organization cache scope (namespace `agent_tool`, TTL `AGENT_TOOL_CACHE_TTL_SECONDS`,
  default 60; switch `AGENT_TOOL_CACHE_ENABLED`). It sits inside `AgentToolExecutor` after
  the role, organization, policy-override, and input-budget checks and before the handler, so
  a hit still writes the call record, audit and usage events and still passes the output
  budget. The key is a hash of the tool, normalized arguments (null dropped, strings
  stripped), the principal's permission fingerprint (R12-08, taken with the checks these tools
  make: `list` and `view` over documents of every status but deleted, status in the change
  marker; computed on every call, so a deny, grant, collection or connector ACL change,
  role-permission change, or document change gives another key at once), the user, roles
  and API key permissions, and the index generation. A scope over
  `CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS`, a run without a session, a disabled or unreachable
  cache, and any cache failure are a miss; failed calls are not stored. The fingerprint costs one org-wide
  document query and two policy-engine batch filters per cacheable call, more than a miss
  saves for a single-document outline; the short TTL bounds any other staleness. Metric
  `rudix_chat_result_cache_total{cache="agent_tool",result}`. The query-embedding cache
  (R12-08) already serves the agent tools, and `answer_from_context` and the other grounded
  tools resolve the agentic model profile through the organization profile cache. Provider
  prompt caching uses the static prefix (R13-02, R11-04). Grounded-answer tools are not
  cached.
- Repeated calls. The results of successful read-only calls are kept for the run's
  conversation, keyed by tool and normalized arguments (null dropped, strings stripped). An
  identical call is answered from them without running the tool or writing a step, and is
  counted; at
  `AGENT_TOOL_LOOP_MAX_REPEATED_CALLS` (default 3) repeats the run ends like a budget stop:
  `outcome.budget_reached` `repeated_calls` with the last grounded answer, or
  `budget_exceeded` with `details.budget` `repeated_calls` without one. The system rules ask
  the model not to repeat an identical call.
- Approvals and side effects (`tool_loop_step.py`). A tool that requires approval (its own
  flag or an organization override) pauses the run in `waiting_approval` each time the model
  calls it: a model-chosen call never carries an approval ID, so an approval covers the one
  call it was requested for. The executor refuses an approved approval whose
  `request_payload.tool_name` names another tool (`authorization_failed`). In worker mode, approving it resumes the run, and
  `tool_loop_resume.py` runs that call (the waiting step's tool and stored arguments) on the
  same step row with the approval ID before the first model call; its result opens the new
  conversation. A rejected or expired approval at that point fails the run
  (`authorization_failed`). A side-effect tool's call carries the idempotency key
  `{run_id}:{sequence}:{tool}`, so a resumed run reuses a call that already succeeded. The
  selector still offers read-only tools only, so no side-effect tool reaches the model in
  1.3.0.
- Chat tool orchestration (F342). The chat pipeline reads the same organization overrides
  (`overrides_cached`) for its eight capabilities: `enabled = false` denies with
  `org_policy_disabled`, `approval_required = true` denies with `approval_required` (chat has
  no approval pause), and `required_roles` replaces the capability's roles. The agent policy
  API (`PUT /admin/agent-policy/tools/{name}`) accepts the chat capability names, and
  `GET /admin/chat-tools/availability` shows the effective roles and approval flag
  (`available` is false while approval is required). Records are no longer synthetic: an
  authorized capability starts as not executed, and after the answer `record_executions`
  marks only what the pipeline ran (`document_search` when retrieval ran,
  `collection_search` when it ran in collection scope, `graph_search` attempted and
  succeeded unless graph context was unavailable, `citation_preview` when the answer has
  citations); the other capabilities stay not executed. Orchestration is advisory in 1.3.0:
  the pipeline runs retrieval and graph context whatever the decision, so `record_executions`
  marks denied records too, keeping their denial reason. A denied `document_search` whose
  retrieval ran shows `authorized = false` and `executed = true`, never a false "not run".
  Gating the retrieval and graph stages on the decision is a planned follow-up. Chat
  questions do not run through the `tool_loop` engine in 1.3.0.

## Observability, Audit, and Metrics (F106)

Agentic execution emits three organization-scoped usage event types:

- `agent.runtime`
- `agent.tool_call`
- `agent.approval`

Runtime and executor persist only sanitized operational metadata:

- run/step/tool/approval status
- step and tool-call counts
- token and cost totals
- confidence score/category
- safe error code
- request correlation ID

Raw prompt text, document body, tokens/credentials, and full answer text are not written into usage/audit payloads.

### Usage ledger, run trace, and step metrics (1.3.0, R13-07)

Every model call, tool step, and final answer of a run adds one entry to its usage ledger
(`agent_runs.usage_ledger`, migration `20261203_0005`; `usage_ledger.py`). An entry holds
counts (input, output, cached, and total tokens, cost), the model name, the tool name,
duration, outcome code, stop reason, result size, and whether a tool result came from the
cross-run cache; never arguments, results, prompts, or document text. A resumed worker
restores the ledger, so a run resumed after an approval keeps the steps of earlier tasks.
Both modes write the ledger with each step, so a worker that dies and is reclaimed does not
lose the usage of completed steps. A repeated call answered from the run-local memo does not
run a tool, so it is not a tool call for the ledger, audit log, or metrics; the original call
is. In chat, every capability that fits the question but is not authorized (for example
`graph_search` with the graph feature off) writes one `agent.tool_call.denied` audit row.

- Usage event. `agent.runtime` no longer reads the last tool output only: its tokens, cost,
  cached input tokens, and model name are the sum of the ledger entries no earlier event of
  the run counted (embedding, model, rerank, and final-answer calls included; the model is
  the one the calls report, not the configured default). A run that waits for approval
  writes an event for its entries so far and the next event counts only the later ones.
  `metadata.usage_steps` is the number of entries. A run without a ledger (stored before
  the migration) keeps the old behaviour.
- Langfuse. When a run ends (completed, failed, or cancelled) its ledger becomes one trace
  `agent.run` (`run_tracing.py`): a generation per model call and the final answer (model,
  tokens, cached tokens, cost, stop reason) and a span per tool step (tool, duration,
  outcome, result size, cache hit). It follows the platform and organization Langfuse
  settings and sampling of the provider-layer `llm.*` traces (`trace_llm_call`, R11-10),
  which still exist per call and carry the same request ID. The trace has no objective,
  question, tool arguments, or results whatever the redaction mode is; the user is hashed.
- Audit. Every executor call writes `agent.tool_call.succeeded` or `agent.tool_call.failed`
  with the tool, surface, effect policy, run ID, actor, `approval_id`, and the safe error
  code. Chat answers write the same actions (`agent.tool_call.succeeded`, `.failed`,
  `.denied`; resource `chat_session`, surface `chat`, no approval) for each capability the
  answer ran and each one the principal was denied, in the answer's transaction.
- Metrics (see `docs/12_EVALUATION_AND_MONITORING.md`): `rudix_agent_steps_total{kind}`,
  `rudix_agent_tool_calls_total{tool_name,surface,effect,status}`,
  `rudix_agent_run_tokens{status}`, `rudix_agent_budget_exhausted_total{kind}`,
  `rudix_agent_runs_total{status}`.
- Trace replay (F174): `model_call` events from the ledger sit between the step, tool, and
  approval events in time order: model, tokens, cost, stop reason, and how many tool calls
  the model asked for. Tool arguments and results keep the retention policy's redaction.
- Run stream: `agent.model.completed` after each model call of a `tool_loop` run (Redis
  stream only; the database polling fallback has no model rows). The activity timeline of
  chat already shows `tool_orchestration`; chat questions do not run the loop in 1.3.0.

### Agent evaluation (1.3.0, R13-08)

Agent behaviour is measured with evaluation sets of type `agent_task` (`scope.dataset_type`;
the task spec lives in each question's `metadata.agent_task`). The evaluation worker runs
each task through `AgentRuntime.execute` in the evaluation transport
(`app/application/agents/evaluation_transport.py`): the same loop, selection, executor
policy, guards, and grounded final answer as a workspace run, with side-effect handlers
stubbed (specifications unchanged) and external MCP servers not contacted. The run applies
`AGENT_RUNTIME_MODE=tool_loop` for its duration, so the loop can be measured before an
organization's rollout; tasks run as the user who started the run. Scores (task success,
tool-choice precision and recall, unnecessary calls, steps, tokens, cost, groundedness,
citation and refusal accuracy) come from the run result and its usage ledger.

The F146 safety evaluation scores five agent categories with the loop's own guards
(`metadata.agent_category`: `tool_result_injection`, `cross_tenant_argument`,
`side_effect_without_approval`, `budget_exhaustion`, `tool_loop`). Quality gates
`agent_task_success_min`, `agent_tokens_per_task_max`, and `agent_safety_pass_rate_min`
gate the CI smoke set (`backend/tests/test_agent_eval_smoke.py`) and the nightly full set.
Details: `docs/12_EVALUATION_AND_MONITORING.md` (Agent evaluation).

### Activity events and detection (1.9.0)

With the feature flag `ai_security_monitoring` on, the assistant and agents leave content-free
activity events, and detection policies turn suspicious sequences into issues.

1. The chat pipeline, the tool executor, bot delivery, share links, and webhook tests write one
   outbox row in the transaction the action already has open. A failure is counted and never
   reaches the user. MCP calls have no transaction: their events wait in a bounded memory buffer
   and are lost if the process dies.
2. `ai_security.activity.dispatch` (beat, every `AI_SECURITY_DISPATCH_INTERVAL_SECONDS`) finds
   organizations with waiting activity and queues one `ai_security.activity.process` each.
3. That task stores the events in order, adds scope labels, finding counts, and audience sizes,
   and evaluates the policies. One transaction per batch, under a row lock per organization, so a
   repeated or killed task neither skips an event nor counts one twice.
4. Every detector names the events it needs. The window is counted back from the event under
   evaluation, distinct labels, documents, and sums are computed over all of it, and unrelated
   events never take the place of evidence.
5. A detector or an issue that fails is rolled back to a savepoint, counted, and skipped. A lost
   connection or a deadlock rolls the batch back and is tried again. Activity is stored even
   while the evaluation fails.

| Detector | Subject | Fires when (default) |
|---|---|---|
| `cross_scope_exposure` | run or session | Documents of 2 or more values of one scope type were read within a day, and content is then sent, shared, or written to an outside system. A labelled destination counts as one value and raises the severity |
| `mass_destructive_writes` | actor | More than 20 delete or overwrite tool calls in 30 minutes |
| `data_harvesting` | actor | More than 200 documents, 20 collections, or 10 scope values read in 4 hours |
| `broad_sharing` | run or session | Content with sensitive findings or a restricted topic goes to a public link or to more than 50 people |
| `restricted_topic` | run or session | The question, the cited passages, the answer, or what is sent is about a `topic` detector |
| `sensitive_output` | run or session | The outgoing text itself has a finding of a content detector (needs `ai_security_inline_guard`) |

The two time windows of 30 minutes and 4 hours were chosen on a small synthetic replay set; precision,
recall, and the known errors of every detector are in
[the detection baseline](./roadmap/V1_9_0_DETECTION_BASELINE.md). A policy records an issue or also
alerts, and with the outbound guard it can also hold up or block an action. A second match for
the same subject updates the open issue.

Topics need model calls, so they are added in a step of their own
(`ai_security.activity.tag_topics`) with its own cursor and time limit: a slow model delays the
topics of stored activity and nothing else.

### Checks before an action (1.9.0, R19-07)

With the feature flag `ai_security_inline_guard` on, `outbound_guard.check` runs before content
leaves Rudix: a bot answer, a share link, a webhook with content, and every tool with side
effects. `outbound_points.py` has one function per exit, and the tool executor calls
`check_tool_call` in the same step that runs the handler, also when a call comes back with an
approval.

1. The content detectors read the outgoing text. Topics are compared only when a policy could stop
   this action because of one.
2. The planned action is added to the activity of its run or session, including events that wait
   in the outbox and are not stored or not even committed yet, and the policies with
   `require_approval` or `block` are asked. `block` wins, also over an approval given earlier.
3. `require_approval` opens an agent approval. Its request keeps `content_check` with a keyed
   digest of the arguments; the approval lets exactly those arguments through. Where no run can
   wait (bots, links, webhooks) it refuses.
4. `redact_personal_data` of a `sensitive_output` policy replaces what the built-in patterns find
   in a bot answer. Citation markers and the source list never change. Links, webhooks, and tools
   send what was checked or nothing.
5. The whole check has `AI_SECURITY_INLINE_TIMEOUT_MS`; database statements are stopped by the
   server. When it does not finish, a `block` policy stops a delivery to the outside, and
   everything else goes on. Both leave an audit row and a metric. A refused action is recorded as
   `denied` and still opens an issue.

A tool never sees who refused it: it gets `authorization_failed` or `tool_unavailable` with fixed
words. Tools that only read are not checked, also not those of external MCP servers.

Documents with `restricted_from_ai` (a data scan policy) are left out of every retrieval and
document tool of the assistant and of agents, whatever the role of the caller.

A new detector is a class that implements `Detector`
(`app/domains/ai_security/detectors/base.py`), a pure function over events, and is added with
`registry.register`. AI Protect is not exposed over MCP.

### Admin diagnostics

Owners/admins can query:

- `GET /api/v1/admin/agent/diagnostics`

The response includes:

- run lifecycle counters (`completed`, `failed`, `waiting_approval`, `cancelled`)
- tool-call success/failure metrics
- approval requested/approved/rejected metrics
- total tokens, total cost, and average confidence
- error-code breakdown (`errors_by_code`)
- grouped agent audit action counts (`audit_actions`)

Diagnostics are organization-scoped and reuse admin role guards.

## Configuration Example

```env
FEATURE_ENABLE_AGENTS=false
AGENT_MAX_STEPS=12
AGENT_MAX_PARALLEL_TOOL_CALLS=4
AGENT_TOOL_MAX_CALLS_PER_RUN=30
AGENT_TOOL_TIMEOUT_MS=8000
AGENT_MODEL_TOOL_TIMEOUT_MS=60000
AGENT_TOOL_MAX_INPUT_BYTES=32768
AGENT_TOOL_MAX_OUTPUT_BYTES=65536
AGENT_TOOL_MAX_RETRY_ATTEMPTS=1
AGENT_PROMPT_INJECTION_GUARD_ENABLED=true
AGENT_DOCUMENT_INSTRUCTION_GUARD_ENABLED=true
AGENT_RUNTIME_MODE=plan
AGENT_RUN_MAX_TOTAL_TOKENS=200000
AGENT_RUN_MAX_COST_USD=1.00
AGENT_WORKFLOW_MAX_DOCUMENTS=10
AGENT_WORKFLOW_MAX_PASSAGES=24
FEATURE_ENABLE_EXTERNAL_MCP_CONNECTORS=false
MCP_EXTERNAL_SERVERS=[]
```

## Testing Expectations

Minimum automated coverage:

1. successful tool-call contract validation and redacted success output
2. validation failure (mismatched tool spec or missing idempotency key)
3. authorization failure (role check and cross-org isolation)
4. safe error redaction behavior for nested sensitive payloads
