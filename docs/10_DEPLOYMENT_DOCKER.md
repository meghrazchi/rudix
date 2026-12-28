# 10 - Deployment and Docker

## Local development architecture

```mermaid
flowchart TD
    FE[Next.js localhost:3000] --> API[FastAPI localhost:8000]
    API --> PG[(PostgreSQL)]
    API --> QD[(Qdrant)]
    API --> S3[(SeaweedFS, S3)]
    API --> RMQ[(RabbitMQ)]
    API --> REDIS[(Redis)]
    RMQ --> WORKER[Celery Worker]
    WORKER --> PG
    WORKER --> QD
    WORKER --> S3
    WORKER --> REDIS
```

## Recommended services

```text
frontend       Next.js dev server or containerized Next.js service
api            FastAPI container
worker         Celery worker container
beat           Celery beat scheduler (exactly one instance; also schedules the stale-document reaper)
postgres       PostgreSQL
qdrant         Qdrant vector database
seaweedfs      SeaweedFS object storage (S3)
rabbitmq       RabbitMQ broker
redis          Redis cache
```

## Example Docker Compose

```yaml
version: "3.9"

services:
  api:
    build:
      context: ./backend
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    ports:
      - "8000:8000"
    env_file:
      - .env
    depends_on:
      - postgres
      - qdrant
      - seaweedfs
      - rabbitmq
      - redis
    volumes:
      - ./backend:/app

  worker:
    build:
      context: ./backend
    command: celery -A app.workers.celery_app:celery_app worker --loglevel=INFO
    env_file:
      - .env
    depends_on:
      - postgres
      - qdrant
      - seaweedfs
      - rabbitmq
      - redis
    volumes:
      - ./backend:/app

  postgres:
    image: postgres:16
    environment:
      POSTGRES_DB: rag_app
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
    ports:
      - "5432:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data

  qdrant:
    image: qdrant/qdrant:latest
    ports:
      - "6333:6333"
      - "6334:6334"
    volumes:
      - qdrant_data:/qdrant/storage

  # seaweedfs: see docker-compose.yml, it needs its start script and credentials

  rabbitmq:
    image: rabbitmq:3-management
    ports:
      - "5672:5672"
      - "15672:15672"

  redis:
    image: redis:7
    ports:
      - "6379:6379"

volumes:
  postgres_data:
  qdrant_data:
  seaweedfs_data:
```

## Current compose baseline in this repository

The active `docker-compose.yml` in repository root includes:

- Services: `api`, `worker`, `beat`, `postgres`, `qdrant`, `seaweedfs`, `seaweedfs-init`, `rabbitmq`,
  `redis` (plus `worker-ingest`, `worker-graph`, `worker-sync`, `worker-eval`, `worker-default` under the
  `pools` profile; staging and production run those five instead of `worker`)
- Healthchecks:
  - `api` via `GET /api/v1/health`
  - `postgres` via `pg_isready`
  - `qdrant` via TCP probe on `6333`
  - `seaweedfs` via its S3 health address and the registration of its volume server
  - `rabbitmq` via `rabbitmq-diagnostics ping`
  - `redis` via `redis-cli ping`
- Persistent volumes:
  - `postgres_data`
  - `qdrant_data`
  - `seaweedfs_data` (`minio_data` stays declared for the files of installations up to 1.9)

The staging and production files in `deploy/compose/` add on top of this:

- A `clamav` service (no host ports, `clamav_data` volume, `start_period: 300s`
  for the first signature download). `MALWARE_SCAN_CLAMAV_HOST: clamav` is set
  on `api`, `worker`, `beat`, and `mcp`; `api` and `worker` wait only for
  `service_started`, so a slow first download does not block the API.
- Redis with `--appendonly yes`, a `redis_data` volume, and `--requirepass`
  when `REDIS_PASSWORD` is set. `REDIS_URL` is
  `redis://:${REDIS_PASSWORD:-}@redis:6379/0`, so env files without the
  password keep working. The healthcheck requires `PONG`, so it fails on `NOAUTH`.
- RabbitMQ with `hostname: rabbitmq` (fixed node name) and a `rabbitmq_data`
  volume, so queued messages survive a recreate.
- Image variables with the previous tags as defaults: `QDRANT_IMAGE`,
  `RABBITMQ_IMAGE`, `REDIS_IMAGE`, `CLAMAV_IMAGE`. Pin the first
  two to the digests running today (`docker compose images` or
  `docker inspect --format '{{index .RepoDigests 0}}' <container>`);
  `deploy/scripts/check_deploy_env.sh` fails a production deploy when they are
  unset or `:latest` and when `REDIS_PASSWORD` is missing or not URL-safe.
- Terraform starts `infra_services` (default
  `postgres rabbitmq redis seaweedfs qdrant`; staging adds `neo4j`) with `--wait`
  before migrations. The integration smoke checks that each default service runs.

Adding the Redis password and volumes recreates `redis` and `rabbitmq`: deploy
it in a maintenance window. In-flight Celery results and rate-limit counters are
lost, and queued RabbitMQ messages are lost once. See `DEPLOYMENT.md` for the
backup freshness gate (`DEPLOY_BACKUP_MAX_AGE_HOURS`, default 26) and the
rollout steps.

Use repo root Make targets for lifecycle:

```bash
make up
make up-d
make down
make logs
make ps
```

## Backend Dockerfile

Production images use a multi-stage build (`backend/Dockerfile`). Base images are pinned by
digest (`python:3.12-slim@sha256:...`, tag kept for readability); refresh the digest with
`docker buildx imagetools inspect python:3.12-slim` and rebuild.

| Stage | Contents |
|---|---|
| `builder` | `build-essential` and uv; `uv sync --frozen --no-dev` into `/opt/venv` |
| `base-runtime` | `apt-get upgrade`, user `rudix` (uid/gid 10001, no login shell), `/opt/venv`, `alembic.ini`, `alembic/`, `scripts/`. No OCR packages, no compiler. |
| `api` | `USER 10001`, `EXPOSE 8000`, `HEALTHCHECK` on `GET /api/v1/health`, `CMD uvicorn`. Also used for `alembic upgrade head` and the `mcp` service. |
| `worker` (last) | Adds `tesseract-ocr` (eng, ara, fas) and `poppler-utils`, then `USER 10001`; `HEALTHCHECK` runs `celery inspect ping -d celery@$HOSTNAME`; `CMD celery ... worker`. |

Build a stage with `docker build --target api backend` or `--target worker`. An untargeted build
produces the full `worker` image. The root `docker-compose.yml` builds `api` and `mcp` from the
`api` target and `worker` and `beat` from the `worker` target. `beat` runs from the worker image
but has no worker node to ping, so compose sets `healthcheck: disable: true` for it.

The virtualenv lives in `/opt/venv`, outside `/app`, so the development bind mount
`./backend:/app` does not hide it. Application files are root-owned and read-only for uid
10001. The app writes nothing under `/app` at runtime: stored files are read into memory,
multipart uploads spool to the system temp directory (`/tmp`), the beat schedule is written to
`/tmp/celerybeat-schedule`, and libraries that cache files (for example tiktoken) use the
system temp directory.

Compose healthchecks for `api` and `mcp` probe health endpoints with `python` +
`urllib.request`, not `curl`.

### Resource limits, shutdown, and log rotation

`deploy/compose/docker-compose.staging.yml` and `docker-compose.production.yml` set, for the
application services:

| Service | `stop_grace_period` | CPU limit | Memory limit | Healthcheck |
|---|---|---|---|---|
| `frontend` | 30s | 1.0 | 1g | `wget /login` |
| `api` | 30s | 2.0 | 2g | `GET /api/v1/health` |
| `worker-ingest`, `worker-graph`, `worker-sync`, `worker-eval`, `worker-default` (0.6.0; one shared `x-worker` anchor) | 120s (finish acknowledged Celery tasks) | 2.0 each | 4g each | `celery inspect ping -d <pool>@$HOSTNAME` |
| `beat` | 10s | 0.5 | 512m | disabled |
| `mcp` | 30s | 1.0 | 1g | `GET /health` |

The limits are conservative starting points, not measured values. Tune them after the R03-09
load baseline (`docs/roadmap/V0_3_0_LOAD_BASELINE.md`). Every service, including the data
services, uses the shared `x-logging` anchor: `json-file` driver, `max-size: 10m`,
`max-file: 5`.

### Upgrading an existing host to non-root images

The images now run as uid 10001 (backend) and `node` (frontend). The application services
mount no named volumes in staging or production, so no ownership change is needed for them.
If you added a local volume or bind mount to `api`, `worker`, or `beat` (for example a shared
`/tmp` or a data directory), give it to uid 10001 once before the first deploy:

```bash
docker run --rm -v <volume>:/data alpine chown -R 10001:10001 /data
```

Data-service volumes (`postgres_data`, `seaweedfs_data`, and so on) are unchanged.

## Worker pools and RabbitMQ (0.6.0)

### Pools (R06-04)

Staging and production run one service per pool instead of the single `worker`. Each runs
`python -m app.workers.pools <name>`, which builds the Celery command from settings and
replaces itself with `celery -A app.workers.celery_app:celery_app worker -Q <queues>
--concurrency <n> --pool <pool> -n <name>@%h [--max-tasks-per-child <n>]`. Compose never
names queues, so renaming a queue (for the quorum cut-over) is an environment change only.
Both deploy paths run `docker compose up -d --remove-orphans`, so the first 0.6.0 deploy
stops the 0.5.0 `worker` container; a host updated by hand needs the same flag, or that
container keeps consuming every queue with the previous image.

| Service | Queues (default) | Load | Default concurrency |
|---|---|---|---|
| `worker-ingest` | `documents.processing` (also embed, index, finalize), `documents.deletion`, `documents.reindex`, `portability` (organization export and import) | **CPU-bound**: PDF parsing, OCR (Tesseract), chunking; memory peaks on large files | 2 |
| `worker-graph` | `documents.graph` | **I/O-bound**: LLM entity and relation extraction, Neo4j writes | 2 |
| `worker-sync` | `connectors.sync` | **I/O-bound**: provider API pages, rate-limit waits | 2 |
| `worker-eval` | `evaluations` (also `safety_evals.run`) | Mixed (LLM calls plus re-ingest); isolated so a full evaluation queue never takes the slots that uploads need | 1 |
| `worker-default` | `default`, `email`, `agents` (C2, default `default`) | Light, I/O-bound; also runs the dead-letter consumer and the queue depth sampler | 2 |

Settings per pool (`<NAME>` = `INGEST`, `GRAPH`, `SYNC`, `EVAL`, `DEFAULT`):
`WORKER_POOL_<NAME>_QUEUES` (comma separated; unset derives them from `CELERY_QUEUE_*`),
`WORKER_POOL_<NAME>_CONCURRENCY`, `WORKER_POOL_<NAME>_POOL` (`prefork`, the default, or
`threads`), and `WORKER_POOL_<NAME>_MAX_TASKS_PER_CHILD` (unset uses
`CELERY_WORKER_MAX_TASKS_PER_CHILD`). Only the default pool sets
`WORKER_CONSUME_DEAD_LETTER=true` and `WORKER_SAMPLE_QUEUE_DEPTH=true` (an explicit value
in the environment wins).

Sizing:

- CPU-bound (`worker-ingest`): concurrency at most the CPU limit of the container (2 by
  default). OCR and large PDFs dominate memory, so also keep concurrency x peak child memory
  under the memory limit; set `CELERY_WORKER_MAX_MEMORY_PER_CHILD_KB` below
  `memory limit / concurrency` so a bloated child is replaced after its task. OCR and large
  PDFs start page worker processes inside the same limits: the budget shared by all tasks
  of the container follows its CPU and memory limits (`INGEST_CPU_BUDGET`, docs/27 "Ingestion
  throughput"), so more CPUs make one large document faster without a higher concurrency.
- Process 1 of a worker container must reap ended page worker processes after a task process was
  killed. The Compose files set `init: true` for every worker, and the Helm chart sets
  `workers.shareProcessNamespace: true` (the pod's pause process is process 1; one container per
  pod). The image has no init process: with plain `docker run`, add `--init`.
- I/O-bound (`worker-graph`, `worker-sync`, `worker-default`): processes mostly wait on the
  network, so concurrency can exceed the CPU count; the limit is memory per child and the
  provider's rate limits (connector sync has its own provider back-off). Raise it in small
  steps while watching `rudix_celery_queue_wait_seconds` and provider 429s.
- `threads` is accepted only with concurrency 1: worker tasks drive one asyncio event loop per
  process (`app/workers/async_runtime.py`) and Celery enforces time limits only in the
  prefork pool. Scale I/O-bound pools with more prefork processes or replicas
  (`docker compose up -d --scale worker-graph=2`; node names include the container hostname).
- The five pools share the 2.0 CPU / 4g limits of the old single worker each; these are
  limits, not reservations. Lower them for small hosts.

Dev: `docker-compose.yml` keeps `worker` (all queues, `make run-worker` locally) and adds the
five pools under the `pools` profile (`docker compose --profile pools up`, then stop
`worker`). Locally: `cd backend && make run-worker-pool POOL=ingest`. The integration compose
keeps one worker. Keep exactly one `beat` everywhere.

### Time limits and recycling (R06-03)

Every task gets a soft and a hard time limit (`CELERY_TASK_TIME_LIMITS`, defaults in
`app/core/settings/worker_platform.py`; other tasks 300 s / 360 s). Children are replaced
after `CELERY_WORKER_MAX_TASKS_PER_CHILD` tasks (default 200; 0 turns it off) and after a
task that leaves them above `CELERY_WORKER_MAX_MEMORY_PER_CHILD_KB` (default 0, off). Details
and failure codes: [27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md#time-limits).

### RabbitMQ configuration

`infra/rabbitmq/rabbitmq.conf` is mounted read-only at
`/etc/rabbitmq/conf.d/20-rudix.conf` and `infra/rabbitmq/enabled_plugins` at
`/etc/rabbitmq/enabled_plugins` in every compose file:

- `consumer_timeout = 1800000` (30 minutes, RabbitMQ's default, now explicit). With
  `acks_late` a task is acknowledged after it returns, so every hard time limit must stay below
  it. `CELERY_BROKER_CONSUMER_TIMEOUT_SECONDS` (default 1800) must equal it; a worker in
  staging or production refuses to start when a hard limit is not below it.
- `prometheus.return_per_object_metrics = true`, so `rabbitmq_queue_messages_ready{queue}`
  on `:15692` is per queue (the 0.5.0 backlog alert needed this).
- Plugins `rabbitmq_management` and `rabbitmq_prometheus`.

The staging and production compose files mount them from `./rabbitmq/` next to the compose
file; `deploy/scripts/deploy_compose_remote.sh` and the Terraform rollout
(`deploy/terraform/main.tf`, used by the release workflow) copy `infra/rabbitmq/` there on
every deploy, and the script stops if the files are missing (Docker would otherwise create
empty directories at the mount paths and RabbitMQ would not start). A host deployed by hand needs the same two files
in `<app path>/rabbitmq/`. Applying the files recreates the `rabbitmq` container once.

### Quorum queues and dead-lettering (R06-05)

`CELERY_QUEUE_TYPE=classic` (default) declares the queues exactly as in 0.5.0.
`CELERY_QUEUE_TYPE=quorum` declares every task queue as a quorum queue with
`x-delivery-limit` (`CELERY_DELIVERY_LIMIT`, default 5) and dead-lettering to
`CELERY_DEAD_LETTER_EXCHANGE` / `CELERY_DEAD_LETTER_QUEUE` (`rudix.dlx` /
`rudix.dead_letter`), published through the topic exchange `CELERY_QUORUM_EXCHANGE`
(`rudix.tasks`) because Celery's native delayed delivery for countdown and ETA retries does
not support direct exchanges. An existing classic queue cannot be redeclared as quorum, so the
switch uses new queue names and drains the old queues: follow the cut-over in
[27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md#dead-letter-queue-and-quorum-cut-over).

### Checking the compose files

`deploy/scripts/check_compose_config.sh` copies every compose file to a temporary directory
with placeholder env files and `RUDIX_*_IMAGE` values and runs `docker compose config -q` on
`docker-compose.yml` (with and without the `pools` profile), staging, production, integration,
and integration plus the stub overlay. It also checks that staging and production define the
five pools, no `worker`, and exactly one `beat`. It exits non-zero on any failure and never
reads a real env file.

## Backend requirements

Direct dependency ranges live in `backend/pyproject.toml`. The exact, hash-verified set that is
installed everywhere (local `make install`, CI, and the Docker image) is `backend/uv.lock`. The
image builder copies uv from a tag- and digest-pinned image, runs `uv sync --frozen --no-dev`
into `/opt/venv`, and the runtime stage copies that virtualenv. Change dependencies with
`make lock` (see `backend/README.md`). The list below is illustrative only.

```text
fastapi
uvicorn[standard]
pydantic
pydantic-settings
sqlalchemy
asyncpg
alembic
celery
redis
pika
boto3
qdrant-client
pymupdf
python-docx
openai
sentry-sdk
python-multipart
tenacity
tiktoken
```

## Frontend deployment

Recommended:

```text
Self-hosted Next.js container behind Nginx or Traefik
```

Frontend env vars:

```env
NEXT_PUBLIC_DEPLOYMENT_ENV=production
NEXT_PUBLIC_APP_URL=https://getrudix.com
NEXT_PUBLIC_API_URL=https://api.getrudix.com/api/v1
NEXT_PUBLIC_AUTH_PROVIDER=clerk
NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=
```

For staging, use the staging domains at frontend build time:

```env
NEXT_PUBLIC_DEPLOYMENT_ENV=staging
NEXT_PUBLIC_APP_URL=https://staging.getrudix.com
NEXT_PUBLIC_API_URL=https://api-staging.getrudix.com/api/v1
```

`NEXT_PUBLIC_*` values are compiled into the Next.js browser bundle during
`npm run build`. Changing container runtime environment variables after the
frontend image has been built does not change the API host used by the browser.
Always rebuild and redeploy the frontend image after changing
`NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_APP_URL`, auth URLs, or other public
frontend settings. The app includes a safety fallback for `staging.getrudix.com`
and `getrudix.com` that replaces stale loopback API URLs with the matching
public HTTPS API endpoint, but the deployment should still set correct
build-time values.

### Frontend image

`next.config.ts` sets `output: "standalone"`. `frontend/Dockerfile` pins `node:24-alpine` by
digest and builds in three stages (`deps`, `build`, `runtime`). The runtime stage copies only
`.next/standalone`, `.next/static`, and `public`; it does not run `npm ci`. It runs as the
`node` user with `HOSTNAME=0.0.0.0`, `PORT=3000`, and `CMD ["node", "server.js"]`, and its
`HEALTHCHECK` fetches `/login` with busybox `wget`. Only `.next/cache` is writable by the
runtime user. The runtime stage removes the base image's bundled `npm`, `npx`, and `corepack`,
which the standalone server does not use; do not `docker exec` npm commands in it.

In standalone mode `next.config.ts` is evaluated once at `next build`: `headers()` (the
security headers from `config/security-headers.mjs`) and `rewrites()` are baked into the
output. Security headers, HSTS, and the CSP therefore come from the **build** environment
(`.env.production` written by CI), like the `NEXT_PUBLIC_*` values. Changing
`NEXT_PUBLIC_CSP_*` or `NEXT_PUBLIC_DEPLOYMENT_ENV` on a running container has no effect;
rebuild the image.

The public pages under `/[locale]` are prerendered at `next build` (R07-01) and served with
`Cache-Control: s-maxage=31536000`; only `/[locale]/status`, `/[locale]/forbidden`,
`/[locale]/403` and the signed-in app render per request. Each build's HTML references that
build's chunk hashes, so a CDN or caching proxy placed in front of the frontend must purge
the public HTML on every deploy. Without one, nothing extra is needed: each image carries its
own prerendered pages.

CDN and request-time configuration (0.8.0, R08-11, R08-12): `NEXT_PUBLIC_ASSET_PREFIX` (unset by
default) sets Next.js `assetPrefix`, so `/_next/static` is loaded from that CDN origin, which
is then added to the CSP `script-src`, `style-src`, `font-src`, and `img-src`. Upload the
image's `.next/static` to the CDN as `_next/static` (or point the CDN origin at the frontend);
those files are content-hashed and already `Cache-Control: public, max-age=31536000,
immutable`. `PUBLIC_ASSET_CACHE_CONTROL` (unset = the Next.js default `public, max-age=0`)
sets `Cache-Control` for `/brand`, `/fonts`, and `/images`, which are not content-hashed, so
the build refuses `immutable` there; a value such as `public, max-age=3600` is safe. Both are
fixed at `next build`: one image for several environments needs one CDN host for all of them.
`NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE=request` (default `build`) makes the browser read the
allowlisted `NEXT_PUBLIC_*` values from `/runtime-config.js` at request time and moves the CSP
to the proxy, so the container's runtime environment wins over the build values; canonical
URLs, `metadataBase`, and the public links stay build-time (`NEXT_PUBLIC_PUBLIC_SITE_URL`).
See `frontend/README.md` "Request-time configuration and CDN".

## Backend deployment options

### Option A: Single VM with Docker Compose

Best for first production launch.

- Deploy API, workers, PostgreSQL, Qdrant, SeaweedFS, RabbitMQ, Redis on one VM.
- Use Traefik or Nginx as reverse proxy.
- Use Let's Encrypt TLS.
- Back up PostgreSQL and the object storage.

### Option B: Managed services

Better for serious production.

```text
API:        AWS ECS / Fly.io / Render / Railway
Workers:    ECS worker service / Fly worker
Postgres:   Managed Postgres
Qdrant:     Qdrant Cloud
Files:      AWS S3 or another managed S3 store
RabbitMQ:   CloudAMQP
Redis:      Upstash / Redis Cloud
Frontend:   Container platform (ECS / Fly.io / Render / Railway / Kubernetes)
```

## Production environment variables

```env
ENVIRONMENT=production
API_BASE_URL=https://api.getrudix.com
FRONTEND_BASE_URL=https://getrudix.com
CORS_ORIGINS=https://getrudix.com
APP_AUTH_AUTO_PROVISION_USERS=false
DATABASE_URL=
QDRANT_URL=
QDRANT_API_KEY=
OBJECT_STORAGE_ENDPOINT=
OBJECT_STORAGE_ACCESS_KEY=
OBJECT_STORAGE_SECRET_KEY=
OBJECT_STORAGE_BUCKET=documents
RABBITMQ_URL=
REDIS_URL=
OPENAI_API_KEY=
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_LLM_MODEL=gpt-5.4-mini
LLM_RETRY_MAX_ATTEMPTS=2
LLM_RETRY_BASE_SECONDS=0.4
LLM_RETRY_MAX_SECONDS=3
OPENAI_LLM_INPUT_COST_PER_MILLION_TOKENS_USD=0.0
OPENAI_LLM_OUTPUT_COST_PER_MILLION_TOKENS_USD=0.0
SENTRY_DSN=
```

With `AUTH_MFA_ENABLED` true (the default), staging and production also need
`AUTH_MFA_ENCRYPTION_KEY` or `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` in the env file: the API
refuses to start without one. `deploy/scripts/check_deploy_env.sh` reports the missing key
before the rollout (an error for production, a warning for staging; key names only, never
values). Set `AUTH_MFA_ENABLED=false` to run without MFA.

For staging and production, the public URL variables must be HTTPS and must not
point to `localhost` or other loopback addresses. The backend uses `API_BASE_URL`
and `FRONTEND_BASE_URL` for redirects, callbacks, email links, and generated
resource URLs. The frontend uses `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_APP_URL`
at build time, so rebuild the frontend image after changing them.

For Rudix-hosted deployments, keep the URL pairs aligned:

| Environment | Frontend URL                   | API URL                                   |
| ----------- | ------------------------------ | ----------------------------------------- |
| Staging     | `https://staging.getrudix.com` | `https://api-staging.getrudix.com/api/v1` |
| Production  | `https://getrudix.com`         | `https://api.getrudix.com/api/v1`         |

### Database roles, pool, and PgBouncer (0.4.0)

Row-level security only constrains a role that does not own the tables and has no
`BYPASSRLS` (`R04-08`). Provision the roles once per database, as the migration owner:

```bash
psql "<owner connection string>" -v ON_ERROR_STOP=1 -f deploy/sql/provision_roles.sql
psql "<owner connection string>" -c "ALTER ROLE rudix_app PASSWORD '<from secret store>'"
psql "<owner connection string>" -c "ALTER ROLE rudix_maintenance PASSWORD '<from secret store>'"
```

The script is idempotent and is not run by the deploy scripts. Then set:

```env
DATABASE_URL=postgresql+asyncpg://rudix_app:...@db:5432/rudix               # API and workers
DATABASE_MIGRATION_URL=postgresql+asyncpg://<owner>:...@db:5432/rudix       # Alembic only
DATABASE_MAINTENANCE_URL=postgresql+asyncpg://rudix_maintenance:...@db:5432/rudix
RLS_ENFORCEMENT=soft            # unset = soft in staging/production, strict in development/test; set strict after the soft-denial week
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=10
DB_POOL_TIMEOUT=30              # seconds a request waits for a pooled connection
DB_STATEMENT_TIMEOUT_MS=30000   # API; 0 = off (default)
DB_IDLE_IN_TRANSACTION_TIMEOUT_MS=60000
```

Each API and worker process opens up to `DB_POOL_SIZE + DB_MAX_OVERFLOW` connections; keep
the sum over all processes below the server's `max_connections`. Alembic uses
`DATABASE_MIGRATION_URL` when set, otherwise `DATABASE_URL`.

PgBouncer in transaction pooling mode: set `DB_PGBOUNCER_MODE=true`. The engine then
disables asyncpg's prepared-statement caches and uses unique prepared-statement names, and
the timeouts are sent with `set_config(..., true)` at the start of every transaction
(PgBouncer ignores startup parameters). Session pooling needs no change.

## Release checklist

Before deployment:

- Run unit tests.
- Run API integration tests.
- Run database migrations (`alembic upgrade head`). When `ENTERPRISE_GRAPH_ENABLED=true`, the migrate step also runs the Neo4j graph migrations (`python scripts/run_graph_migrations.py`, or `make migrate-graph` from `backend/`); `deploy/scripts/deploy_compose_remote.sh` and the Terraform rollout (`deploy/terraform/main.tf`) do this automatically. The API only runs graph migrations at startup in development/test unless `GRAPH_MIGRATIONS_ON_STARTUP=true`.
- Redis, RabbitMQ, and Qdrant outages no longer abort API boot: the API logs `startup.dependency_unavailable` and `/ready` reports the dependency as down (each `/ready` call retries the Redis and Qdrant connection, so the API recovers without a restart), so verify `/ready` after deploy.
- Verify Qdrant collection exists.
- Verify the storage bucket exists (`seaweedfs-init` ended with code 0).
- Verify RabbitMQ and worker connectivity.
- Verify Redis connectivity.
- Verify staging/production public URLs use the HTTPS frontend and API domains.
- Verify auth token validation.
- Verify file upload size limits.
- Verify Sentry events.
- Verify structured logs.
- Run sample RAG evaluation set.

## Edge proxy, scaling, and environment parity (0.8.0)

Staging and production compose run a Caddy edge proxy (`R08-01`). Compose stays the supported
fallback to the Helm chart ([docs/28](./28_KUBERNETES_HELM_DEPLOYMENT.md)).

### Edge and ports

- `edge` (`${CADDY_IMAGE:-caddy:2}`) is the only service with published ports: `80`, `443`,
  and `443/udp` (HTTP/3; harmless when the host firewall drops UDP). `frontend` (3000), `api`
  (8000), `mcp` (8010), and `matomo` (8081 in `0.7.0`) are no longer published; they are
  reached only on the compose network. Open only 80 and 443 in the host firewall.
  `EDGE_HTTP_BIND` and `EDGE_HTTPS_BIND` (defaults `80` and `443`) set the host side of those
  ports; see "Behind a host reverse proxy" below.
- Configuration: `deploy/compose/edge/Caddyfile` plus snippet files, mounted read-only from
  `./edge` next to the compose file. Terraform and `deploy_compose_remote.sh` copy the
  directory; certificates and ACME state live in the `edge_data` and `edge_config` volumes.
- Sites: `RUDIX_APP_HOST` to `frontend:3000`; `RUDIX_API_HOST` to `api:8000`, with `/mcp*` to
  `mcp:${MCP_HTTP_PORT}` (profile `mcp`); `RUDIX_MATOMO_HOST` to `matomo:80` when
  `EDGE_MATOMO=on`. Host defaults are the hosts each file already uses
  (`staging.getrudix.com`, `api-staging.getrudix.com`, `getrudix.com`, `api.getrudix.com`).
- TLS: `EDGE_TLS_MODE=acme` (default) obtains certificates automatically, with
  `EDGE_ACME_EMAIL` as the optional account contact; `EDGE_TLS_MODE=files` reads
  `./edge/certs/cert.pem` and `./edge/certs/key.pem`, which the operator places on the host
  (git-ignored; one certificate must cover every edge host); `EDGE_TLS_MODE=internal` uses
  Caddy's local CA and makes no ACME requests (for an edge behind a host reverse proxy).
- Configuration upload: Terraform copies `deploy/compose/edge/` in one upload (one SSH
  connection), so the rollout stays under host SSH rate limits such as `ufw limit` or fail2ban.
- `EDGE_NOINDEX` (staging default `true`, production `false`) adds
  `X-Robots-Tag: noindex, nofollow` on every edge host. Security headers stay with the
  frontend and the API (both already send HSTS in staging and production), so the edge does not repeat them.
- `EDGE_MAX_REQUEST_BODY` (default `26MiB`) caps request bodies on the API host. It is coupled to
  the backend `MAX_UPLOAD_SIZE_MB` (default 25) plus headroom for multipart framing: raise both
  together, or uploads fail at the edge with `413` before the API can answer. Use binary units
  (`MiB`): Caddy reads `MB` as 1,000,000 bytes, so `26MB` is smaller than the backend's 25 MiB.
- Access logs are JSON on stdout with the query string replaced by `?redacted` and the
  `Authorization`, `Proxy-Authorization`, `Cookie`, `X-Api-Key`, and `Set-Cookie` headers
  deleted.
- Forwarded headers: the edge sets `X-Forwarded-For`, `-Proto`, and `-Host` itself and ignores
  values a client sends (no `trusted_proxies`). The API and MCP set
  `FORWARDED_ALLOW_IPS=${FORWARDED_ALLOW_IPS:-*}`: only containers on the compose network can
  reach them once their ports are closed. When that network is shared with other workloads,
  set `FORWARDED_ALLOW_IPS` to the compose subnet (for example the `docker network inspect`
  subnet of the project network) instead of `*`.
- Matomo: browsers reach it only through the edge. Set `EDGE_MATOMO=on` and
  `RUDIX_MATOMO_HOST` (DNS pointing at the host), and `NEXT_PUBLIC_MATOMO_URL` to
  `https://<that host>`. An empty `RUDIX_MATOMO_HOST` with `EDGE_MATOMO=on` leaves the edge
  without a valid site and it does not start.

#### Behind a host reverse proxy

When the host already runs nginx (or Apache) for other sites, that proxy keeps ports 80 and
443 and its certificates, and the edge moves to loopback. Add to the environment file
(`STAGING_ENV_FILE` / `PRODUCTION_ENV_FILE`):

```bash
EDGE_TLS_MODE=internal
EDGE_HTTP_BIND=127.0.0.1:8080
EDGE_HTTPS_BIND=127.0.0.1:8443
```

Then proxy each Rudix host (`RUDIX_APP_HOST`, `RUDIX_API_HOST`) to the edge over TLS, sending
the host name as SNI so Caddy picks the matching site. An nginx `server` block per host, with
the host's existing `listen 443 ssl`, `server_name`, and certificate lines:

```nginx
location / {
    proxy_pass https://127.0.0.1:8443;
    proxy_ssl_server_name on;
    proxy_ssl_name $host;
    proxy_set_header Host $host;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_buffering off;
    proxy_read_timeout 1d;
    client_max_body_size 26m;
}
```

The certificate between nginx and the edge comes from Caddy's local CA and stays on the
loopback interface, so nginx does not verify it (`proxy_ssl_verify` stays off). The edge
does not trust forwarded headers, so in this layout the API records the proxy's address
(the Docker bridge gateway) as the client IP for `last_used_ip` and per-IP limits.

The Caddyfile is validated in CI (`deploy-config`, step "Validate Caddyfile", every TLS,
noindex, and Matomo variant); Caddy is not needed locally. The external reachability check and
the TLS scan are operator steps on staging ([docs/11](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
"Edge and TLS").

### Scaling behind the edge (Compose fallback, R08-02)

No service sets `container_name`, and the edge resolves `frontend`, `api`, and `mcp` with
`dynamic a` upstreams (`least_conn`, passive health: a replica that refuses connections or
answers `502`/`503`/`504` three times is skipped for 30 seconds, and a request is retried on
another replica for up to 5 seconds). Server-sent events flush immediately; WebSockets and long
streams close after 24 hours and stay open for 5 minutes across an edge config reload.

```bash
docker compose -f docker-compose.production.yml up -d --scale api=3 --scale frontend=2
```

Never scale `beat` (one per deployment). Workers scale per pool (`--scale worker-ingest=2`).
`api` stops with `stop_grace_period: 45s`, above
`UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN` (default 20) plus `API_SHUTDOWN_DRAIN_SECONDS` (default 0)
plus margin; raise the grace period together with either value.

### Profiles and COMPOSE_PROFILES

Both files define the same services (`R08-12`); optional services sit behind profiles, and
`COMPOSE_PROFILES` (written to the host `.env`, which `docker compose` reads) chooses them per
environment:

| Profile | Services | Release default |
| --- | --- | --- |
| `graph` | `neo4j` | staging (`TF_VAR_compose_profiles: graph`) |
| `analytics` | `matomo-db`, `matomo` | production (`TF_VAR_compose_profiles: analytics`) |
| `mcp` | `mcp` | off |
| `pooler` | `pgbouncer` | off |
| `redis-split` | `redis-cache` | off |
| `docproc` | `docproc` (1.5.0) | off |

Terraform writes `COMPOSE_PROFILES=<compose_profiles>` when the variable is not empty (an
empty value leaves a `COMPOSE_PROFILES` line in the env file in charge).
`deploy_compose_remote.sh` uses `DEPLOY_COMPOSE_PROFILES` when set, otherwise a
`COMPOSE_PROFILES` line in the env file, otherwise the release defaults above. Dependencies on
`neo4j` are `required: false`, so an inactive `graph` profile does not break `up`. Set several
profiles with a comma: `COMPOSE_PROFILES=analytics,pooler`.

- `pooler`: `pgbouncer` (`${PGBOUNCER_IMAGE:-edoburu/pgbouncer:latest}`; pin it) in
  transaction mode, configured from environment (`DB_HOST`, `DB_NAME`, `DB_USER`,
  `DB_PASSWORD`, `POOL_MODE`, `AUTH_TYPE` default `scram-sha-256`, `MAX_CLIENT_CONN` default
  500, `DEFAULT_POOL_SIZE` default 20; names follow that image), no host ports. The application
  uses it only when the operator sets `DATABASE_URL` to `pgbouncer:5432` and
  `DB_PGBOUNCER_MODE=true`; `DATABASE_MIGRATION_URL` must keep pointing at `postgres:5432`,
  because migrations need a session-mode connection.
- `redis-split`: `redis-cache` (`${REDIS_IMAGE:-redis:7}`, `--maxmemory
  ${REDIS_CACHE_MAXMEMORY:-256mb} --maxmemory-policy allkeys-lru`, no persistence, the same
  `requirepass` rule as `redis`). Cached values move there only when the operator sets
  `REDIS_CACHE_URL=redis://:<password>@redis-cache:6379/0` in the env file (contract 5.2.7):
  rate limits, tickets, pub/sub, and cache version keys stay on `REDIS_URL`. The main `redis`
  now runs with an explicit `--maxmemory-policy noeviction`, the Redis default, so state keys
  are never evicted.
- `docproc` (1.5.0, `R15-02`): the Rust document-processing service
  (`${RUDIX_DOCPROC_IMAGE}`, built from `services/docproc/Dockerfile`). No published port;
  workers reach `http://docproc:8091`. It gets no application env file, only
  `DOCPROC_SHARED_SECRET` (32+ characters), the documents bucket, and its own storage
  credentials `DOCPROC_S3_ACCESS_KEY` / `DOCPROC_S3_SECRET_KEY` limited to that bucket
  (the bundled SeaweedFS creates the identity from the two values; never use the administrator's
  key).
  The container runs read-only, with no capabilities and `no-new-privileges`.
  `check_deploy_env.sh` fails production (warns on staging) when the profile is on and those
  values are missing, the secret is short, or the access key is `OBJECT_STORAGE_ROOT_USER`. OCR
  (R15-04) uses the PDFium library and the `eng`, `ara`, `fas`, `deu`, `spa`, `fra`
  traineddata that the image ships; `DOCPROC_OCR_THREADS` (default: the container's CPUs)
  sizes the page pool. PDF extraction (R15-05) uses the same PDFium binding;
  `DOCPROC_EXTRACT_THREADS` (default: the container's CPUs) sizes its page-analysis pool.
  `DOCPROC_ISOLATE_PDFIUM` (default `true`) runs the PDFium part of each OCR and extraction
  job in a per-job worker process of the same binary that the service kills at the request
  deadline or above `DOCPROC_WORKER_MEMORY_BYTES` (default 1 GiB; the container's own limit is
  `DOCPROC_MEMORY_LIMIT`, default 2560m for two jobs); keep it on outside development (each job then starts one extra process, which
  the read-only, no-capability container allows).
  R15-08: the release workflow deploys the signed docproc digest (`RUDIX_DOCPROC_IMAGE`,
  written by Terraform next to the api and worker images), and `check_deploy_env.sh` also
  requires that image to be pinned (a tag other than `latest`, or a digest; from the env file
  or the workflow's environment) when the profile is on. `rollback.sh` restores the tag's
  docproc image when the release has one; roll every engine back to `python` before rolling
  back to a release without it (the rollback then also removes `docproc` from
  `COMPOSE_PROFILES` in the host `.env`; a registry error other than "not found" fails the
  rollback before the host changes). The engine rollout order and gates are in
  [roadmap/V1_5_0_ROLLOUT.md](./roadmap/V1_5_0_ROLLOUT.md).
  Nothing calls the service until the R15-03 engine switches are set; the local file binds it to
  `127.0.0.1:8091` for host-run workers (`make up-docproc`). See
  [`services/docproc/README.md`](../services/docproc/README.md).
- Bucket versioning: `OBJECT_STORAGE_BUCKET_VERSIONING=true` (default `false`) makes `seaweedfs-init` turn
  versioning on. Old versions of overwritten and deleted objects are kept until they are
  removed, so storage grows. See "Object storage" below.

### Environment parity

| Service | Development (`docker-compose.yml`) | Staging | Production |
| --- | --- | --- | --- |
| `edge` | not defined (host ports) | on | on |
| `frontend` | not defined (`npm run dev`) | on | on |
| `api` | on, port 8000 | on, scaled behind edge | on, scaled behind edge |
| `worker` / `worker-<pool>` | `worker`; pools under `pools` | five pools | five pools |
| `beat` | on | on (one) | on (one) |
| `mcp` | profile `mcp`, port 8010 | profile `mcp` | profile `mcp` |
| `postgres`, `qdrant`, `seaweedfs`, `seaweedfs-init`, `rabbitmq`, `redis` | on, host ports | on | on |
| `clamav` | on, port 3310 | on | on |
| `neo4j` | profile `enterprise-graph` | profile `graph` (enabled) | profile `graph` |
| `matomo-db`, `matomo` | on, Matomo on port 8081 | profile `analytics` | profile `analytics` (enabled) |
| `pgbouncer` | not defined | profile `pooler` | profile `pooler` |
| `redis-cache` | not defined | profile `redis-split` | profile `redis-split` |
| `ollama`, `vllm`, `litellm` | profiles | not defined | not defined |

Staging and production may differ only in environment identity and public URLs
(`ENVIRONMENT`, `API_BASE_URL`, `FRONTEND_BASE_URL`, `CORS_ORIGINS`, `NEXT_PUBLIC_*` URLs),
`ENTERPRISE_GRAPH_ENABLED` and its `NEO4J_*` wiring, the edge host and noindex defaults, and
scale and resources. `backend/tests/test_compose_parity.py` enforces this, and
`deploy/scripts/check_compose_config.sh` checks both files with every profile and fails when a
service other than `edge` publishes a port, or `edge` publishes one other than 80 or 443.

## Object storage

The Compose files run SeaweedFS 4.59 (Apache License 2.0) as one container, `seaweedfs`, and a
setup job, `seaweedfs-init` ([ADR 0002](./adr/0002-seaweedfs-object-storage.md),
[ADR 0003](./adr/0003-remove-minio-neutral-storage-names.md)). Another S3 store:
[INSTALL.md](./INSTALL.md#other-s3-storage). Coming from MinIO:
[runbooks/MINIO_TO_SEAWEEDFS.md](./runbooks/MINIO_TO_SEAWEEDFS.md).

| Setting | Meaning |
|---|---|
| `OBJECT_STORAGE_ROOT_USER`, `OBJECT_STORAGE_ROOT_PASSWORD` | Administrator. Required, 8 characters or more |
| `OBJECT_STORAGE_ACCESS_KEY`, `OBJECT_STORAGE_SECRET_KEY` | The application. With values of its own it reaches only `OBJECT_STORAGE_BUCKET` |
| `DOCPROC_S3_ACCESS_KEY`, `DOCPROC_S3_SECRET_KEY` | docproc, limited to the bucket (optional) |
| `OBJECT_STORAGE_READONLY_ACCESS_KEY`, `..._SECRET_KEY` | Backup jobs, read-only (optional) |
| `OBJECT_STORAGE_ENDPOINT` | Address of another S3 store; SeaweedFS then stays idle |
| `SEAWEEDFS_VOLUME_SIZE_MB` (1024) | Size at which SeaweedFS starts a new volume file |
| `SEAWEEDFS_MIN_FREE_SPACE` (`1GiB`) | Below this much free disk space it refuses uploads |
| `OBJECT_STORAGE_BOOTSTRAP_BUCKET` (`true`) | The API creates the bucket when it is missing |
| `SEAWEEDFS_IMAGE` | Another version than the pinned and tested one |

### Names up to 1.9

The old names are deprecated and still read. The new one wins when both have a value; an empty
value does not count. They go away together with the rest of the upgrade help
([ADR 0003](./adr/0003-remove-minio-neutral-storage-names.md#what-goes-later)).

| New | Up to 1.9 |
|---|---|
| `OBJECT_STORAGE_ROOT_USER`, `OBJECT_STORAGE_ROOT_PASSWORD` | `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD` |
| `OBJECT_STORAGE_ACCESS_KEY`, `OBJECT_STORAGE_SECRET_KEY` | `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` |
| `OBJECT_STORAGE_BUCKET`, `OBJECT_STORAGE_BUCKET_VERSIONING` | `MINIO_BUCKET`, `MINIO_BUCKET_VERSIONING` |
| `OBJECT_STORAGE_BOOTSTRAP_BUCKET` | `MINIO_BOOTSTRAP_BUCKET` |
| `OBJECT_STORAGE_ENDPOINT` | `MINIO_ENDPOINT`, only outside the Compose files: Helm, programs on the host |
| GitHub secret `PRODUCTION_OBJECT_STORAGE_BACKUP_PATH` | `PRODUCTION_MINIO_BACKUP_PATH` |
| `object_storage` in `GET /ready` and `READINESS_REQUIRED_DEPENDENCIES` | `minio` |

- The Compose files set the address themselves and ignore `MINIO_ENDPOINT`, so an env file that still
  names the old MinIO host reaches SeaweedFS.
- A variable of the process wins over one in an env file, whichever name it has.
- Images from before the rename read only the old names. Keep them in the env file until a rollback
  to such an image is no longer planned.
- `MINIO_DATA_MIGRATED` keeps its name: it is about the old MinIO files.
- Gone without a replacement: `MINIO_IMAGE` and the Compose profile `minio`.

### Behaviour

What to know, also when you come from MinIO:

- **No web console and no `mc`.** Port 9001 is gone. Use any S3 client. Keys are changed in the
  env file; recreate the container afterwards.
- **Deleted files.** Their bytes stay on the disk until the volume file is compacted. SeaweedFS
  does that by itself when more than 30% of a volume is garbage. To do it now:

  ```bash
  docker compose exec -T seaweedfs weed shell -master 127.0.0.1:9333 <<'END'
  lock
  volume.vacuum -garbageThreshold 0.01
  unlock
  END
  ```

- **Restart.** Stopping takes about 10 seconds and starting with data 10 to 20. The health check
  turns green only when files can be read.
- **Memory.** About 140 MB idle, up to 600 MB seen under load. Plan 1 GB.
- **Server-side encryption** is not available without a key service. Requests that ask for it
  fail with 500. Rudix asks for it only in backups (`BACKUP_S3_SSE`).
- **Names.** `//` in a key becomes `/`, `\\` becomes `/`, and one part between slashes has at most
  255 bytes. Rudix builds its keys from IDs, so it is not affected.
- **Versioning** works (old versions, delete markers). Lifecycle rules for old versions are not
  complete in SeaweedFS and MFA delete does not exist, so remove old versions with an S3 client.
- **Backup.** Use `backup_run.py --kind objects`. A copy of the volume of a running store is not
  consistent.

Alerts (`infra/observability/prometheus/rules/storage.yml`):

| Alert | What to do |
|---|---|
| `RudixStorageDown` | `docker compose ps seaweedfs`, then its logs. A start that refuses names the setting |
| `RudixStorageDiskLow` | Enlarge the disk or compact deleted files (above) |
| `RudixStorageReadOnly` | The disk is full: make space, then restart `seaweedfs` if uploads still fail |
| `RudixStorageErrors` | Look for errors in the logs of `seaweedfs`; check the disk |

One node keeps one copy of each file. For more, use a managed S3 store or run a SeaweedFS cluster
(separate masters, volume servers, filers with a shared database, replication, and signed
internal traffic) and set `OBJECT_STORAGE_ENDPOINT`. Rudix does not test such a cluster.

## Backup strategy

Backups are encrypted on the host before they leave it and are stored in a separate backup
bucket, in another account or region than the application data (0.8.0, R08-06). They are
off by default (`BACKUP_ENABLED=false`). Runbook: [runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md).

| Kind | What runs | Schedule (suggested) | Primary recovery path |
|---|---|---|---|
| `postgres` | `pg_dump -Fc` in the `postgres:16` image, then `scripts/backup_run.py --kind postgres` encrypts and uploads it | daily | Managed PostgreSQL point-in-time recovery; the dump is the provider-independent copy |
| `qdrant` | one snapshot per deployment collection (`QDRANT_COLLECTION` and its generations), downloaded, encrypted, uploaded, deleted from the server | daily | Snapshot restore; or rebuild from PostgreSQL chunks ([runbooks/DR_VECTOR_INDEX_LOSS.md](./runbooks/DR_VECTOR_INDEX_LOSS.md)) |
| `objects` | incremental encrypted mirror of `OBJECT_STORAGE_BUCKET` keyed by ETag and size | daily | Provider replication plus bucket versioning when the storage is managed S3 |
| `neo4j` | not built: Neo4j Community cannot dump online; an operator backup may write its own marker | operator | Rebuild the graph from documents |
| secrets | the env file or secret manager | on change | The secret manager's own versioning |

How it works:

- Format: `RUDIXBK1`, streaming AES-256-GCM in 4 MiB chunks. Each chunk is bound to the
  header, its position, and whether it is the last one, so tampering, reordering, and
  truncation are detected on restore. The key file (`BACKUP_ENCRYPTION_KEY_FILE`) holds the
  base64 of 32 random bytes (`openssl rand -base64 32`); it is never logged or uploaded.
- Every upload also requests server-side encryption (`BACKUP_S3_SSE`, default `AES256`). A backup
  bucket on SeaweedFS needs `BACKUP_S3_SSE=none`: it refuses the header without a key service.
- After each successful run the runner writes `<BACKUP_PREFIX>/<kind>/latest.json` (completion
  time, object key, size, SHA-256 of the ciphertext). No hostname, path, or secret goes in it.
- `scripts/backup_restore.py` downloads, checks the SHA-256, and decrypts; for PostgreSQL it
  prints the `pg_restore` command. `scripts/verify_postgres_restore.py` checks a restored
  database (revision, tables, RLS policies, indexes, row-count floors).

Compose (staging and production): profile `backup` defines two one-shot services,
`backup-postgres-dump` (`postgres:16`, writes the dump to the `backup_work` volume) and
`backup-runner` (worker image). They never start with `up`. Copy
`deploy/scripts/run_compose_backup.sh` to the application directory and run it from a host
systemd timer or cron entry (examples in the script):

```bash
./run_compose_backup.sh production all        # or postgres | qdrant | objects
```

Set in the env file: `BACKUP_ENABLED=true`, `BACKUP_BUCKET`, `BACKUP_S3_*` (or an instance
role), `BACKUP_ENCRYPTION_KEY_HOST_FILE` (the key file on the host, mode `0400`, owned by uid
`10001`), and optionally `BACKUP_DATABASE_URL` (a libpq URL; default: the Compose `postgres`
service). Kubernetes: the chart's `backup` CronJobs ([28_KUBERNETES_HELM_DEPLOYMENT.md](./28_KUBERNETES_HELM_DEPLOYMENT.md)).

Freshness and the deploy gate:

- With `BACKUP_FRESHNESS_CHECK_ENABLED=true`, the beat task `ops.backups.check_freshness`
  exports the marker age (`rudix_backup_last_success_timestamp_seconds{kind}`); alerts
  `RudixBackupStale` and `RudixBackupFreshnessUnknown` fire on stale or missing markers.
- The release workflow's backup gate keeps its SSH file-age check by default
  (`DEPLOY_BACKUP_GATE=ssh`). Set the repository variable `DEPLOY_BACKUP_GATE=marker` once
  a release with `scripts/check_backup_freshness.py` runs on the host and the markers are
  fresh: the gate then runs that check inside the api container
  (`deploy/scripts/check_backup_markers.sh`). The `PRODUCTION_*_BACKUP_PATH` secrets stay
  required by the secret check until the SSH gate is removed.

Restore drills: `deploy/scripts/restore_drill.sh` restores the latest backups into scratch
stores, verifies them, and prints a record template for
[runbooks/RESTORE_DRILL_LOG.md](./runbooks/RESTORE_DRILL_LOG.md). No drill has been recorded
yet; RPO and RTO are measured on staging, not here.

## Scaling strategy

Scale these independently:

| Component      | Scaling method (Compose) | Scaling method (Helm chart, docs/28) |
| -------------- | ------------------------ | ------------------------------------ |
| Frontend       | More frontend containers behind the edge proxy | `frontend.replicas` (2), or HPA / KEDA on CPU and memory |
| FastAPI        | More API containers (one uvicorn process each) | `api.replicas` (2); KEDA on in-flight requests and open streams per replica (min 2), or HPA on CPU and memory |
| MCP server     | One `mcp` service (profile) | `mcp.replicas` (2) when `mcp.enabled` |
| Celery workers | Per pool: `WORKER_POOL_<NAME>_CONCURRENCY` or more `worker-<pool>` replicas | Per pool: `workers.pools.<pool>.replicas` and `concurrency`; KEDA on queue depth and p95 queue wait (min 1) |
| Celery beat    | Exactly one, never scaled | Exactly one (`Recreate`), never autoscaled |
| PostgreSQL     | Managed DB, read replicas later | External; the chart's connection budget bounds the connections all replicas can open |
| Qdrant         | Dedicated node/cluster          | External |
| Object storage | Managed S3, or your own SeaweedFS cluster | External |
| RabbitMQ       | Managed RabbitMQ                | External |
| Redis          | Managed Redis                   | External |

## Production readiness diagram

```mermaid
flowchart TD
    Code[Code Commit] --> CI[CI Tests]
    CI --> Build[Build Docker Images]
    Build --> Migrate[Run DB Migrations]
    Migrate --> DeployAPI[Deploy FastAPI]
    Migrate --> DeployWorker[Deploy Workers]
    DeployAPI --> Health[Health Checks]
    DeployWorker --> WorkerHealth[Worker Health Checks]
    Health --> Smoke[Smoke Tests]
    WorkerHealth --> Smoke
    Smoke --> Monitor[Sentry + Logs]
```
