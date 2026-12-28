# 04 - Component Diagrams

This document was rewritten from the code for `1.0.0` (R10-06). Every diagram names the files
it was drawn from. Only components that exist in the repository are drawn. Optional components
are marked optional and are off unless their setting or compose profile enables them. Nothing
here is a plan; planned work is listed in the section "Not drawn".

## 1. System overview

```mermaid
flowchart LR
    Browser[Browser]
    Bots[Slack and Teams bots]
    Integrators[API clients and SDK]
    McpClients[MCP clients]

    Edge[Edge proxy - Caddy]
    FE[Frontend - Next.js app]
    API[API - FastAPI]
    MCP[MCP server]

    subgraph Async[Async processing]
        MQ[RabbitMQ]
        Beat[Celery beat]
        Pools[Celery worker pools]
    end

    subgraph Data[Data stores]
        PG[(PostgreSQL primary)]
        Replica[(PostgreSQL replica - optional)]
        Pooler[PgBouncer - optional]
        Redis[(Redis)]
        Qdrant[(Qdrant)]
        S3[(Object storage, S3)]
        Neo4j[(Neo4j - optional)]
        ClamAV[ClamAV]
    end

    subgraph Obs[Observability]
        Prom[Prometheus and Alertmanager]
        Lf[Langfuse - optional]
        Otel[OpenTelemetry collector - optional]
    end

    LLM[LLM and embedding providers]

    Browser --> Edge
    Integrators --> Edge
    McpClients --> Edge
    Bots --> Edge
    Edge --> FE
    Edge --> API
    Edge --> MCP
    FE --> API
    MCP --> API
    API --> Pooler
    Pooler --> PG
    API --> PG
    API --> Replica
    API --> Redis
    API --> Qdrant
    API --> S3
    API --> ClamAV
    API --> Neo4j
    API --> MQ
    Beat --> MQ
    MQ --> Pools
    Pools --> PG
    Pools --> Redis
    Pools --> Qdrant
    Pools --> S3
    Pools --> Neo4j
    API --> LLM
    Pools --> LLM
    Prom -. scrapes .-> API
    Prom -. scrapes .-> Pools
    API -. traces .-> Otel
    API -. traces .-> Lf
```

Drawn from: `docker-compose.yml`, `deploy/compose/docker-compose.production.yml` (services,
profiles `pooler`, `mcp`, `analytics`), `deploy/compose/edge/Caddyfile`, `app/main.py`,
`app/clients/` (one factory per client), `app/mcp/server.py`, `app/core/tracing.py`,
`app/core/langfuse_tracer.py`, `infra/observability/`, `infra/langfuse/`.

Notes:

- The edge proxy is the only container with published ports in the staging and production
  compose files. It routes the app host to the frontend, the API host to the API, and `/mcp*`
  to the MCP server (profile `mcp`). Security headers come from the frontend and the API.
- The MCP server calls the same domain services as the API; it is an adapter, not a bypass
  (`docs/13`, `docs/15`).
- ClamAV scans uploads in the request path and, for connector items, in the ingestion bridge
  (`app/domains/documents/services/malware_scan.py`).
- Chat reaches the LLM provider from the API process, ingestion embedding and graph extraction
  from the worker pools (`app/application/chat/pipeline/`, `app/workers/ingestion/stages/`).

## 2. Frontend

```mermaid
flowchart TD
    Req[Request] --> Proxy[proxy.ts - locale and route gate]
    Proxy -->|RUDIX_ROUTE_GATE=enforce, no session hint cookie| Login[307 to the login page]
    Proxy -->|public path or hint present| Pages[App Router pages]
    Pages --> Shell[Protected app layout - role and permission gates]
    Shell --> Query[TanStack Query]
    Query --> Clients[Typed API clients - src/lib/api]
    Clients --> Session[Session store - access token in memory]
    Clients --> API[API]
    Pages --> Rt[Runtime config script - /runtime-config.js]
    Shell --> RT[Realtime - SSE events and chat WebSocket]
    RT --> API
```

Drawn from: `frontend/src/proxy.ts` (locale middleware, `RUDIX_ROUTE_GATE`, session hint
cookie, `redirectToLogin`), `frontend/src/lib/runtime-config-script.ts`,
`frontend/src/lib/auth/session-store.ts`, `frontend/src/lib/api/`,
`frontend/src/app/`. The gate only checks that the non-secret session hint cookie exists. It
never reads tokens or roles; role and permission checks stay in the protected layout and the
backend. The access token is held in memory only (`no-token-in-local-storage.test.tsx`).

## 3. API surface by domain

Routers live in `backend/app/interfaces/http/`; `app/api/router.py` collects them (with the
health routes from `app/api/health.py`) into `api_router`, which `app/main.py` mounts under
`API_PREFIX`. Each module is a thin adapter: it
authenticates, authorises, calls an application workflow or a domain service, and returns a
Pydantic response. The generated list of every route is `docs/api/ROUTE_INDEX.md`.

```mermaid
flowchart TD
    Router[api_router under API_PREFIX]
    Router --> Auth[Identity: auth, auth_account, auth_mfa, auth_sso, security_sessions, scim, scim_discovery]
    Router --> Docs[Knowledge: documents, collections, verified_answers, graph_explorer, org_memory]
    Router --> Chat[Chat: chat, chat_sessions, chat_shares, chat_answer_shares, chat_feedback, chat_trust, chat_ws_ticket, events]
    Router --> Agents[Agents: agent_runs, agent_workflows]
    Router --> Conn[Connectors: connectors, connector_platform, connector_sync, connector_discovery]
    Router --> Bill[Billing: billing, billing_subscription, billing_webhooks, quotas]
    Router --> Admin[Admin and operations: admin_*, failed_jobs, feature_flags, notifications, org_settings, team, team_invitations]
    Router --> Eval[Quality: evaluations, evaluation_sets, quality_gates, safety_evals, ab_testing, feedback_review, rag_profiles, model_profiles]
    Router --> Rep[Reports: reports, analytics, query_analytics, observability, pipeline, provider_observability, web_vitals]
    Router --> Pub[Public: public_status, public_contact, metrics, bots public routes]
```

Drawn from: the file list of `app/interfaces/http/` and the router prefixes in each module.
Admin routes in `admin_*.py` are organisation-scoped and role-gated. API keys and service
accounts authenticate through the same dependencies as users and need scopes
(`app/auth/credential_scopes.py`, `docs/29`).

## 4. Application pipelines

```mermaid
flowchart LR
    subgraph ChatP[Chat pipeline - app/application/chat]
        direction LR
        T1[HTTP transport] --> P
        T2[SSE transport] --> P
        T3[WebSocket transport] --> P
        P[ChatPipeline] --> S1[authorize] --> S2[guard] --> S3[resolve_config] --> S4[shortcut] --> S5[rewrite] --> S6[direct_answers] --> S7[retrieve] --> S8[rerank_pack] --> S9[generate] --> S10[verify] --> S11[persist]
    end
    subgraph Ingest[Ingestion chain - app/workers/ingestion]
        direction LR
        E1[extract] --> E2[clean_detect] --> E3[dlp] --> E4[chunk] --> E5[embed] --> E6[index] --> E7[finalize] --> E8[graph_extract] --> E9[graph_relations]
    end
```

Drawn from: `app/application/chat/pipeline/pipeline.py` (the stage list in `run`),
`app/application/chat/pipeline/stages/`, `app/application/chat/transports/` (`http.py`,
`sse.py`, `ws.py`, `ws_resume.py`, `resume_buffer.py`), `app/workers/ingestion/chain.py`
(`CHAIN_ORDER`), `app/workers/ingestion/stages/`.

Notes:

- All three chat transports run the same `ChatPipeline`. The read phase ends after the
  `shortcut` stage so no database connection is held during generation
  (`READ_PHASE_LAST_STAGE`).
- `INGEST_PIPELINE_MODE` selects the distributed chain (one Celery task per stage, state in
  `document_processing_stages`) or the inline run (`app/workers/ingestion/pipeline.py`). The
  stage `ocr` module is used by `extract`. `graph_extract` is optional and runs after
  `finalize`.
- The request path writes the task to the transactional outbox (`app/application/outbox.py`,
  `app/application/documents/task_outbox.py`); the `outbox.relay` beat task publishes rows
  left pending.
- Agent runs are in `app/application/agents/` (submission, worker execution, run reaper) and
  `app/domains/agents/` (runtime, tools, budgets).

## 5. Celery pools and queues

```mermaid
flowchart LR
    subgraph Queues[RabbitMQ queues - default names of CELERY_QUEUE_*]
        Qp[documents.processing - also embedding tasks]
        Qd[documents.deletion]
        Qr[documents.reindex]
        Qg[documents.graph]
        Qs[connectors.sync]
        Qv[evaluations]
        Qdef[default - also agent runs]
        Qm[email]
        Dl[dead-letter queue]
    end
    subgraph Pools[Worker pools - python -m app.workers.pools NAME]
        Ingest[ingest]
        Graph[graph]
        Sync[sync]
        Eval[eval]
        Default[default]
    end
    Qp --> Ingest
    Qd --> Ingest
    Qr --> Ingest
    Qg --> Graph
    Qs --> Sync
    Qv --> Eval
    Qdef --> Default
    Qm --> Default
    Dl --> Default
    Beat[Celery beat] --> Qdef
```

Drawn from: `app/workers/queues.py` (`task_queue_names`, classic and quorum declarations,
dead-letter exchange), `app/workers/pools.py` (`POOL_NAMES`, `default_pool_queues`),
`app/workers/celery_app.py` (beat schedule), `app/core/settings/workers.py`
(`CELERY_QUEUE_TYPE`, `classic` by default; `quorum` is optional), `app/core/settings/celery.py`
(queue names). `CELERY_QUEUE_DOCUMENTS_EMBEDDING` defaults to `documents.processing` and
`CELERY_QUEUE_AGENTS` to `default`; set either to its own name to give it a separate queue
(the ingest and default pools pick it up). The default pool also runs
the dead-letter consumer and the queue depth sampler. Pool queues can be overridden with
`WORKER_POOL_<NAME>_QUEUES`. Beat tasks include `outbox.relay`, `documents.reap_stale`,
`agents.runs.reap`, `usage.touch.flush`, `maintenance.retention.purge`,
`agents.traces.purge`, `maintenance.partitions.ensure`, `vector_index.drop_retired`, `ops.beat.heartbeat`,
`auth.tokens.purge_expired`, and the `billing.*` reconcile and retention tasks.

## 6. PostgreSQL

```mermaid
flowchart TD
    API[API requests] -->|bind tenant: set_config per transaction| Primary
    Workers[Worker tasks - RudixTask binds the tenant] --> Primary
    Beat[Cross-tenant beat tasks] -->|maintenance session| Maint[DATABASE_MAINTENANCE_URL - BYPASSRLS role]
    Maint --> Primary
    Reports[Reporting routes] -->|replica only when lag is fresh and low| Replica
    Mig[Alembic] -->|DATABASE_MIGRATION_URL - owner role| Primary
    Pooler[PgBouncer, transaction mode - optional] --> Primary
    API -.->|DB_PGBOUNCER_MODE=true| Pooler
    Primary[(Primary: tenant tables with RLS policies)]
    Replica[(Replica - optional, DATABASE_REPLICA_URL: read-only session)]
    Primary -->|streaming replication| Replica
```

Drawn from: `app/db/session.py`, `app/db/tenant_context.py`, `app/db/rls.py` (`strict`,
`lookup`, `identity` and `pending` lists), `app/db/replica.py` (`reporting_session`, lag
sampling and `rudix_db_replica_routed_total`), `deploy/sql/provision_roles.sql`,
`deploy/sql/force_rls.sql`, `deploy/compose/docker-compose.production.yml` (profile
`pooler`). The table list with the RLS class of each table is generated in
[06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md). `RLS_ENFORCEMENT` is `soft` in staging
and production until an operator sets `strict`
([32_UPGRADE_0_9_TO_1_0.md](./32_UPGRADE_0_9_TO_1_0.md)). Migrations bypass the pooler.

## 7. Redis roles

| Role | Used for | Drawn from |
|---|---|---|
| State (`REDIS_URL`) | rate-limit counters and semaphores, WebSocket tickets, WebSocket resume buffers, realtime event fan-out, usage-touch counters, cache version keys, auth rate limits | `app/rate_limit/`, `app/domains/chat/services/ws_ticket_service.py`, `app/application/chat/transports/resume_buffer.py`, `app/application/realtime/publisher.py`, `app/auth/usage_touch.py`, `app/interfaces/http/auth_common.py` |
| Cache (`REDIS_CACHE_URL`, optional) | cached values only; falls back to the state client when unset | `app/clients/redis_client.py` (`cache_redis_client`), `app/core/cache.py` |
| Broker | not Redis: Celery uses RabbitMQ | `app/workers/celery_app.py` |

Redis outages do not fail chat runs: the resume buffer stops writing and the run continues
unbuffered. The realtime stream answers `503 realtime_unavailable` without Redis
(`app/interfaces/http/events.py`).

## 8. Qdrant generations and alias

```mermaid
flowchart LR
    Alias[(Alias - QDRANT_COLLECTION_ALIAS)] --> G2[Generation N collection - active]
    G1[Generation N-1 collection - retired] -.-> Alias
    G3[Generation N+1 collection - building] -.->|swap after verify| Alias
    Chat[Chat retrieval] -->|organization filter| Alias
    Ingest[index stage] --> Alias
    Build[vector_index.build task] --> G3
    State[(vector_index_generations rows)] --- Alias
```

Drawn from: `app/domains/vector_index/services/lifecycle_service.py` (`adopt`, `verify`,
`swap`, `rollback`), `app/domains/vector_index/services/qdrant_ops.py`,
`app/workers/vector_index_tasks.py`, `scripts/vector_index.py`, `app/clients/qdrant_client.py`.
The alias is optional: without `QDRANT_COLLECTION_ALIAS` the configured collection is used
directly. Every payload and filter carries `organization_id`. The runbook is
[27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md).

## 9. Storage, graph, bots, MCP, and telemetry

| Component | What the code does | Drawn from |
|---|---|---|
| Object storage (SeaweedFS or another S3 store) | private object storage behind `app/clients/object_storage.py`; documents, avatars, backups; no public object URLs | `app/clients/object_storage_client.py`, `app/clients/object_storage.py` |
| Neo4j (optional) | GraphRAG store, opt-in with the graph flags; admin graph routes read it | `app/clients/neo4j_client.py`, `app/domains/graph/`, `docs/21` |
| MCP server | streamable HTTP or stdio; tools, resources and prompts with the same policies as the API; side-effect tools stay API-only | `app/mcp/` (`main.py`, `server.py`, `tool_catalog.py`, `policy.py`, `rate_limit.py`) |
| Bots | Slack and Teams installations, user mappings and delivery; admin routes under `/admin/bots`, inbound under `/bots` | `app/interfaces/http/bots.py`, `app/domains/bots/services/` |
| Prometheus and Alertmanager | `/metrics` on the API and the worker metrics port, SLO rules, dashboards | `app/core/metrics*.py`, `infra/observability/` |
| OpenTelemetry (optional) | OTLP trace export, sampling and redaction | `app/core/tracing*.py` |
| Langfuse (optional) | self-hosted LLM tracing with redaction and sampling | `app/core/langfuse_tracer.py`, `infra/langfuse/`, `docs/18` |
| Alternative auth providers (optional) | `AUTH_PROVIDER=clerk`, `supabase` or `internal_jwt` verify bearer tokens through a JWKS or shared key instead of the built-in password login; SAML single sign-on is per organisation | `app/auth/factory.py`, `app/auth/providers/jwt_jwks_provider.py`, `app/core/settings/auth.py` |
| Sentry (optional) | error reporting on the API and, when configured, the frontend | `app/core/sentry.py` |

## Not drawn

- A cross-encoder reranker service: Planned (not implemented), post-1.0.
- Kubernetes: the Helm chart in `deploy/helm/rudix` deploys the same components; see
  [28_KUBERNETES_HELM_DEPLOYMENT.md](./28_KUBERNETES_HELM_DEPLOYMENT.md).
