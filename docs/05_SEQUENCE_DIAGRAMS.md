# 05 - Sequence Diagrams

This document was rewritten from the code for `1.0.0` (R10-06). Each sequence names the files
it was drawn from. Only behaviour that exists in the code is drawn. The component view is in
[04_COMPONENT_DIAGRAMS.md](./04_COMPONENT_DIAGRAMS.md).

## 1. Upload to indexed

Drawn from: `app/interfaces/http/documents.py` (`upload_document`),
`app/application/documents/workflows.py` (`upload_document_workflow`),
`app/application/documents/task_outbox.py`, `app/application/outbox.py`,
`app/workers/outbox_tasks.py` (`outbox.relay`), `app/workers/ingestion/chain.py`
(`CHAIN_ORDER`), `app/workers/ingestion/stage_task.py`, `app/workers/ingestion/stages/`,
`app/workers/document_reaper_tasks.py`.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API as API (documents upload route)
    participant AV as ClamAV
    participant S3 as Object storage
    participant DB as PostgreSQL
    participant MQ as RabbitMQ
    participant W as Ingest pool worker
    participant Q as Qdrant

    U->>API: POST documents upload (file)
    API->>API: auth, role and permission, rate limit, size, extension, MIME, magic bytes
    API->>API: quota check (storage bytes)
    API->>AV: scan bytes
    AV-->>API: clean (infected: 422, scan unavailable: reject or bypass by setting)
    API->>DB: duplicate check (hash)
    API->>S3: put object (private bucket)
    API->>DB: insert document row (uploaded) and outbox row, one transaction
    API->>DB: commit
    API->>MQ: publish documents.process (after commit)
    API-->>U: 201 document id
    Note over API,MQ: A failed publish leaves the outbox row pending
    MQ->>W: documents.process
    W->>DB: claim document (processing_task_id), start run
    loop each stage in CHAIN_ORDER
        W->>DB: lease stage row, run stage, mark completed
        W->>MQ: dispatch next stage task before ack
    end
    Note over W: extract, clean_detect, dlp, chunk, embed, index, finalize, graph_extract
    W->>S3: extract reads the original object
    W->>DB: chunk and metadata rows (with organization_id)
    W->>Q: index writes vectors with organization-scoped payload
    W->>DB: finalize: status indexed, claim cleared, usage and audit
```

Notes:

- Beat task `outbox.relay` publishes pending outbox rows, so a broker outage does not strand
  an upload in `uploaded`. Consumers are idempotent: a duplicate `documents.process` finds the
  claim held.
- A redelivered stage message finds its row completed and dispatches the next stage again.
  `documents.reap_stale` re-queues a run whose lease expired.
- `INGEST_PIPELINE_MODE=inline` runs the same stages in one task (`pipeline.py`).

## 2. Chat over HTTP

Drawn from: `app/interfaces/http/chat.py` (`POST ""`, `POST /query/stream`),
`app/application/chat/transports/http.py`, `app/application/chat/transports/sse.py`,
`app/application/chat/pipeline/pipeline.py`, `app/application/chat/pipeline/stages/`.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API as API chat route
    participant P as ChatPipeline
    participant R as Redis
    participant Q as Qdrant
    participant DB as PostgreSQL
    participant L as LLM provider

    U->>API: POST chat (question, scope)
    API->>P: run on the request session
    P->>DB: authorize: org, document and session access, quota, cite permission
    P->>P: guard: prompt-injection check on the question
    P->>DB: resolve_config: RAG profile, model profile, flags
    P->>DB: shortcut: verified answer (shadow mode)
    Note over P,DB: read phase ends, connection returns to the pool
    P->>L: rewrite (optional), embed query (cache in Redis)
    P->>Q: retrieve with organization and document filters
    P->>P: rerank and pack context
    P->>L: generate from the packed context only
    P->>P: verify: citations must be retrieved chunk ids, confidence scoring
    P->>DB: persist: messages, citations, trust metadata, usage event
    P-->>API: finished context
    API-->>U: 200 answer, citations, confidence
```

Notes:

- `POST /chat/query/stream` runs the same pipeline and sends Server-Sent Events. Stages
  `authorize` to `resolve_config` finish before the response starts, so refusals keep their
  HTTP status. A client disconnect cancels the run and records partial usage.
- Weak or no support keeps the not-found behaviour; the answer is never invented.
- Retrieved text is untrusted input; it is passed as context, never as instructions.

## 3. Chat over WebSocket with a ticket, and resume

Drawn from: `app/interfaces/http/chat_ws_ticket.py`, `app/application/chat/ws_auth.py`,
`app/domains/chat/services/ws_ticket_service.py`, `app/interfaces/http/chat.py`
(`/ws`), `app/application/chat/transports/ws.py`, `ws_resume.py`, `resume_buffer.py`,
`app/domains/chat/schemas/chat_ws.py`.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant API as API
    participant R as Redis
    participant P as ChatPipeline

    U->>API: POST chat ws-ticket (bearer token)
    API->>R: store single-use ticket (user, organisation, session ids)
    API-->>U: ticket
    U->>API: open /chat/ws?ticket=...
    API->>R: consume ticket
    API->>API: reload user, session and membership, role from membership
    API-->>U: connection.ready
    U->>API: chat.start
    API->>P: run (events buffered per run in Redis)
    P-->>API: stage events
    API-->>U: retrieval.started, generation.delta, ..., chat.completed
    Note over U,API: connection drops mid-run
    API->>P: run continues for the resume grace window
    U->>API: new ticket, open /chat/ws
    U->>API: chat.resume (message_id, last_stream_sequence)
    API->>R: read buffer for this user and organisation
    alt buffer exists
        API-->>U: chat.resumed, missed events, then live events
    else buffer gone, message stored
        API-->>U: chat.resumed (replayed 0), chat.completed rebuilt from the stored message
    else Redis down or expired
        API-->>U: chat.error resume_unavailable
    end
```

Notes:

- The handshake order is ticket, then `Authorization` header. A `?token=` query parameter is
  rejected (`query_token_removed`, closed with 4401) since `1.0.0`.
- Other commands: `chat.cancel`, `heartbeat.pong`. The resume key contains the organisation
  and the user of the connection, so another principal cannot read a buffer.

## 4. Password login with an MFA challenge

Drawn from: `app/interfaces/http/auth.py` (`login`), `app/domains/auth/services/mfa_login.py`
(`login_gate`), `app/interfaces/http/auth_mfa.py` (`public_router`, `verify_challenge`),
`app/domains/auth/services/session_issuer.py` (`issue_session`),
`app/interfaces/http/auth_cookies.py`.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant FE as Frontend
    participant API as API
    participant DB as PostgreSQL

    U->>FE: email and password
    FE->>API: POST auth login
    API->>API: auth rate limit by email and address
    API->>DB: load user, check lockout and password hash
    API->>API: unverified email check
    API->>DB: login_gate: organisation policy, enrolment state
    alt second factor required
        API->>DB: store one-time challenge token
        API-->>FE: mfa challenge (token only, no session)
        U->>FE: TOTP code or recovery code
        FE->>API: POST auth mfa verify (challenge_token, code)
        API->>API: rate limit by token and by user
        API->>DB: consume challenge, verify code
        API->>DB: issue_session
    else no second factor needed
        API->>DB: issue_session
    end
    API-->>FE: access token in the body, refresh token in an httpOnly cookie, session hint cookie
```

Notes:

- When the policy requires enrolment, login returns an enrolment challenge and the user
  starts and confirms TOTP through `/auth/mfa/enrolment/start` and `/confirm`.
- Refresh and organisation switch apply the same gate (`mfa_login.check_refresh`), so no login
  path skips the challenge. Sensitive routes can also require step-up
  (`app/interfaces/http/auth_mfa.py`, `/step-up`).
- The MFA secrets are encrypted with the key named in
  [32_UPGRADE_0_9_TO_1_0.md](./32_UPGRADE_0_9_TO_1_0.md).

## 5. SSO SAML callback

Drawn from: `app/interfaces/http/auth_sso.py` (`sso_discover`, `sso_initiate`,
`sso_callback`), `app/domains/sso/` (SAML validation), `app/domains/auth/services/session_issuer.py`.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant FE as Frontend
    participant API as API
    participant IdP as Identity provider
    participant DB as PostgreSQL

    U->>FE: work email
    FE->>API: POST auth sso discover
    API-->>FE: organisation has SSO (by verified domain)
    FE->>API: GET auth sso organization initiate
    API-->>U: redirect to IdP with AuthnRequest and RelayState
    U->>IdP: sign in
    IdP->>API: POST auth sso organization callback (SAMLResponse form post)
    API->>DB: load SSO config (enabled, certificate present)
    alt no certificate
        API-->>U: 503 sso_certificate_missing
    else certificate present
        API->>API: validate signature, audience, conditions, replay of assertion id
        API->>DB: resolve or provision user, select active membership
        API->>DB: issue_session (auth_method sso, MFA deferred to the IdP)
        API-->>U: 302 redirect to the frontend callback page, refresh cookie set
        U->>API: POST auth token refresh (cookie)
        API-->>U: access token
    end
```

Notes:

- The access token is not placed in the redirect URL; the callback page reads the session
  through the refresh cookie (`SSO_CALLBACK_TOKEN_IN_URL` is a deprecated compatibility
  switch, removal `1.1.0`). Failures are audited with a reason and return a safe 400.

## 6. Refresh with rotation

Drawn from: `app/interfaces/http/auth.py` (`refresh_access_token`, `_refresh_access_token`),
`app/interfaces/http/auth_cookies.py`, `app/domains/auth/services/mfa_login.py`
(`check_refresh`).

```mermaid
sequenceDiagram
    autonumber
    participant FE as Frontend
    participant API as API
    participant DB as PostgreSQL

    FE->>API: POST auth token refresh (refresh cookie, same-origin check)
    API->>DB: load refresh session by id
    alt token hash matches the session
        API->>API: organisation claim equals the session organisation
        API->>DB: MFA gate for the session (check_refresh)
        API->>DB: rotate: new refresh token, old one retired
        API-->>FE: new access token, new refresh cookie
    else token was already rotated (reuse)
        API->>DB: revoke the session (refresh_token_reuse_detected)
        API->>DB: audit auth.token.reuse_detected
        API-->>FE: 403, session hint cleared
    else session revoked or expired
        API-->>FE: 401, session hint cleared
    end
```

## 7. Billing webhook

Drawn from: `app/interfaces/http/billing_webhooks.py` (`receive_billing_webhook`),
`app/domains/billing/providers/`, `app/domains/billing/services/billing_events.py`,
`app/workers/billing_tasks.py`.

```mermaid
sequenceDiagram
    autonumber
    participant PP as Payment provider
    participant API as API
    participant DB as PostgreSQL

    PP->>API: POST billing webhooks provider (signed body)
    API->>API: configured provider only (else 404), body at most 1 MiB
    API->>API: verify signature and timestamp
    alt invalid
        API-->>PP: 400 invalid_signature or stale_timestamp
    else valid
        API->>PP: fetch checkout subscription if the event needs it (no transaction open)
        API->>DB: process_event: dedupe by event id, update subscription and invoices
        alt processing fails
            API->>DB: mark event failed (code only)
            API-->>PP: 500, provider retries
        else processed
            API->>DB: commit
            API-->>PP: 200 received, status
        end
    end
```

Notes: beat tasks `billing.reconcile_subscriptions`, `billing.enforce_grace_periods` and
`billing.purge_webhook_events` repair missed events and apply grace periods.

## 8. Agent run with approval

Drawn from: `app/interfaces/http/agent_runs.py`, `app/application/agents/run_submission.py`,
`app/application/agents/worker_execution.py`, `app/application/agents/run_reaper.py`,
`app/workers/agent_tasks.py`, `app/domains/agents/`.

```mermaid
sequenceDiagram
    autonumber
    actor U as Member
    actor A as Admin
    participant API as API
    participant DB as PostgreSQL
    participant MQ as RabbitMQ
    participant W as Default pool worker

    U->>API: POST agent runs (objective, mode)
    API->>DB: validate, quota, store run queued with request snapshot, outbox row
    API->>MQ: publish agents.run.execute
    API-->>U: 201 run id (queued)
    MQ->>W: agents.run.execute
    W->>DB: take the lease, rebuild principal from membership and roles
    W->>W: plan tools, check role, organisation and budgets before each call
    alt a tool needs approval
        W->>DB: create approval, run waits
        A->>API: POST approval decision (approved)
        API->>DB: run back to queued, outbox row for agents.run.resume
        API->>MQ: publish agents.run.resume
        MQ->>W: agents.run.resume
        W->>DB: lease, replay completed steps, continue
    end
    W->>DB: steps, tool results (redacted), final status, release lease
    U->>API: GET agent runs id
    API-->>U: status, steps, safe errors
```

Notes: `agents.approvals.expire` fails runs whose approval expired; `agents.runs.reap`
recovers a run whose lease expired. This is the `AGENT_RUN_EXECUTION=worker` path; the default,
`inline`, runs the same runtime
inside the request.

## 9. Reindex with alias swap

Drawn from: `scripts/vector_index.py`, `app/domains/vector_index/services/lifecycle_service.py`,
`app/domains/vector_index/services/reindex_service.py`,
`app/domains/vector_index/services/qdrant_ops.py`, `app/workers/vector_index_tasks.py`.

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant CLI as scripts/vector_index.py
    participant DB as PostgreSQL
    participant MQ as RabbitMQ
    participant W as Ingest pool worker
    participant Q as Qdrant

    Op->>CLI: adopt (once)
    CLI->>DB: generation 1 row for the current collection
    CLI->>Q: create alias on that collection
    Op->>CLI: build --enqueue (new embedding model)
    CLI->>DB: register a building generation
    CLI->>MQ: vector_index.build
    loop until the walk is done
        MQ->>W: vector_index.build (pages from build_cursor)
        W->>Q: write vectors to the new collection
        W->>DB: commit cursor per document, re-enqueue itself
    end
    W->>DB: verify (counts), state verified
    Op->>CLI: swap (dry run), then swap --yes
    CLI->>Q: one alias update call, old to new
    CLI->>DB: new generation active, old retired
    Note over Op,Q: rollback points the alias back at the newest retired generation
    Op->>CLI: drop-retired --yes (after the grace period and checks)
    CLI->>Q: delete retired collections
```

The procedure and its checks are in
[27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md).
