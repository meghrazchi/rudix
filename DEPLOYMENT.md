# Deployment Guide

Step-by-step instructions for setting up CI/CD and deploying Rudix to staging and production using GitHub Actions, Docker Compose, and SSH.

---

## Canonical Deployment URLs

Use these exact public URLs for Rudix-hosted deployments:

| Environment | Frontend URL                   | Browser API base URL                      | Backend origin URL                 |
| ----------- | ------------------------------ | ----------------------------------------- | ---------------------------------- |
| Staging     | `https://staging.getrudix.com` | `https://api-staging.getrudix.com/api/v1` | `https://api-staging.getrudix.com` |
| Production  | `https://getrudix.com`         | `https://api.getrudix.com/api/v1`         | `https://api.getrudix.com`         |

Do not use `localhost`, `127.0.0.1`, or placeholder domains in deployed
staging/production secrets. The frontend image must be built with the matching
`NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_APP_URL` values because Next.js embeds
those public variables into the browser bundle at build time.

---

## Table of Contents

1. [Prerequisites](#1-prerequisites)
2. [Prepare the Server](#2-prepare-the-server)
3. [Generate SSH Deploy Keys](#3-generate-ssh-deploy-keys)
4. [Create a GitHub PAT for GHCR](#4-create-a-github-pat-for-ghcr)
5. [Set Up GitHub Environments](#5-set-up-github-environments)
6. [Add GitHub Secrets](#6-add-github-secrets)
7. [Build the ENV File](#7-build-the-env-file)
8. [Trigger the First Deploy](#8-trigger-the-first-deploy)
9. [Verify the Deployment](#9-verify-the-deployment)
10. [Set Up Production Backups](#10-set-up-production-backups)
11. [Set Up Accuracy Evaluation (Optional)](#11-set-up-accuracy-evaluation-optional)
12. [Set Up Sentry (Optional)](#12-set-up-sentry-optional)
13. [Rollback](#13-rollback)

---

## 1. Prerequisites

Install these on your **local machine** before starting:

```bash
# GitHub CLI
brew install gh          # macOS
# or https://cli.github.com for Linux/Windows

# Authenticate
gh auth login

# Verify
gh auth status
```

Your server needs:

- Ubuntu 22.04 or later (or any Docker-capable Linux)
- Docker Engine ≥ 24
- Docker Compose plugin (`docker compose` not `docker-compose`)
- Open ports: `80`, `443`, `8000` (API), `3000` (frontend)

Install Docker on the server:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # allow your deploy user to run docker
```

---

## 2. Prepare the Server

SSH into your server and create the app directory:

```bash
# Staging
ssh ubuntu@<staging-ip>
sudo mkdir -p /opt/rudix
sudo chown ubuntu:ubuntu /opt/rudix

# Production
ssh ubuntu@<production-ip>
sudo mkdir -p /opt/rudix
sudo chown ubuntu:ubuntu /opt/rudix
```

---

## 3. Generate SSH Deploy Keys

Run this on your **local machine** — once for staging, once for production:

```bash
# Staging key
ssh-keygen -t ed25519 -C "github-actions-staging" -f ~/.ssh/rudix_staging_deploy -N ""

# Production key
ssh-keygen -t ed25519 -C "github-actions-production" -f ~/.ssh/rudix_production_deploy -N ""
```

Copy each public key to its server:

```bash
# Staging
ssh-copy-id -i ~/.ssh/rudix_staging_deploy.pub ubuntu@<staging-ip>

# Production
ssh-copy-id -i ~/.ssh/rudix_production_deploy.pub ubuntu@<production-ip>
```

Keep the **private key** (`~/.ssh/rudix_staging_deploy`) — you will paste its contents into GitHub secrets in step 6.

---

## 4. Create a GitHub PAT for GHCR

GitHub Actions pushes Docker images to the GitHub Container Registry (GHCR). You need a Personal Access Token (PAT) for this.

1. Go to **GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic)**
2. Click **Generate new token (classic)**
3. Set expiry to **No expiration** (or rotate annually)
4. Select scope: **`write:packages`** (includes `read:packages`)
5. Click **Generate token** and copy the value — you only see it once

---

## 5. Set Up GitHub Environments

GitHub Environments let you protect production deploys with required reviewers.

1. Go to your repo → **Settings → Environments**
2. Click **New environment** → name it `staging` → click **Configure environment**
   - No protection rules needed for staging
3. Click **New environment** → name it `production` → click **Configure environment**
   - Enable **Required reviewers** → add yourself or your team
   - Enable **Prevent self-review** (recommended)

---

## 6. Add GitHub Secrets

Go to your repo → **Settings → Secrets and variables → Actions**.

All secrets below go under **Repository secrets** (not environment secrets), unless noted otherwise.

### 6a. Container Registry

| Secret          | Value                         |
| --------------- | ----------------------------- |
| `GHCR_USERNAME` | Your GitHub username          |
| `GHCR_TOKEN`    | The PAT you created in step 4 |

### 6b. OpenAI (used in integration smoke test)

| Secret           | Value                             |
| ---------------- | --------------------------------- |
| `OPENAI_API_KEY` | `sk-...` from platform.openai.com |

### 6c. Staging Server

| Secret                    | Value                                                                          |
| ------------------------- | ------------------------------------------------------------------------------ |
| `STAGING_SSH_HOST`        | Staging server IP or hostname                                                  |
| `STAGING_SSH_PORT`        | SSH port — omit if `22`                                                        |
| `STAGING_SSH_USER`        | Linux user, e.g. `ubuntu`                                                      |
| `STAGING_SSH_PRIVATE_KEY` | Full content of `~/.ssh/rudix_staging_deploy`                                  |
| `STAGING_SSH_KNOWN_HOSTS` | Verified `known_hosts` line(s) for the staging host — see [6f](#6f-host-keys)  |
| `STAGING_APP_PATH`        | `/opt/rudix`                                                                   |
| `STAGING_ENV_URL`         | `https://staging.getrudix.com`                                                 |
| `STAGING_ENV_FILE`        | Full `.env` file content — see [step 7](#7-build-the-env-file)                 |
| `FRONTEND_ENV_STAGING`    | Browser-safe frontend-only env overrides — see [step 7](#7-build-the-env-file) |

### 6d. Production Server

| Secret                            | Value                                                          |
| --------------------------------- | -------------------------------------------------------------- |
| `PRODUCTION_SSH_HOST`             | Production server IP or hostname                               |
| `PRODUCTION_SSH_PORT`             | SSH port — omit if `22`                                        |
| `PRODUCTION_SSH_USER`             | Linux user, e.g. `ubuntu`                                      |
| `PRODUCTION_SSH_PRIVATE_KEY`      | Full content of `~/.ssh/rudix_production_deploy`               |
| `PRODUCTION_SSH_KNOWN_HOSTS`      | Verified `known_hosts` line(s) — see [6f](#6f-host-keys)       |
| `PRODUCTION_APP_PATH`             | `/opt/rudix`                                                   |
| `PRODUCTION_ENV_URL`              | `https://getrudix.com`                                         |
| `PRODUCTION_ENV_FILE`             | Full `.env` file content — see [step 7](#7-build-the-env-file) |
| `FRONTEND_ENV_PRODUCTION`         | Browser-safe frontend-only env overrides                       |
| `PRODUCTION_POSTGRES_BACKUP_PATH` | `/opt/backups/postgres`                                        |
| `PRODUCTION_OBJECT_STORAGE_BACKUP_PATH` | `/opt/backups/object-storage` (`PRODUCTION_MINIO_BACKUP_PATH`, the name up to 1.9, still counts) |
| `PRODUCTION_QDRANT_BACKUP_PATH`   | `/opt/backups/qdrant`                                          |
| `PRODUCTION_BACKUP_CHECK_OK`      | `yes` (confirms backups are running before deploy)             |

Each backup path may be a single file or, as in the examples above, a
directory of timestamped dumps. Before Terraform runs, the production job calls
`deploy/scripts/check_remote_backups.sh`, which requires every path to exist and
to contain at least one regular file modified within the last
`DEPLOY_BACKUP_MAX_AGE_HOURS` hours (default `26`, so a daily backup always
passes). A failure names only the failing store (`postgres`, `object-storage`, or
`qdrant`) and blocks the deploy. See [step 10](#10-set-up-production-backups).

Optional repository **variables** (Settings → Secrets and variables → Actions →
Variables) for the production job:

| Variable                       | Default | Effect                                                                                    |
| ------------------------------ | ------- | ----------------------------------------------------------------------------------------- |
| `DEPLOY_BACKUP_MAX_AGE_HOURS`  | `26`    | Maximum age of the newest backup file per path (positive integer; also read as a secret). |
| `DEPLOY_ALLOW_UNPINNED_IMAGES` | `false` | `true` downgrades the unpinned-image errors of the env check (step 7) to warnings.        |

**To paste a private key:** open the file and copy everything including the header and footer lines:

```
-----BEGIN OPENSSH PRIVATE KEY-----
...
-----END OPENSSH PRIVATE KEY-----
```

### 6e. Add All Secrets with the gh CLI (faster)

```bash
# Container registry
gh secret set GHCR_USERNAME --body "your-github-username"
gh secret set GHCR_TOKEN    --body "ghp_..."

# OpenAI
gh secret set OPENAI_API_KEY --body "sk-..."

# Staging
gh secret set STAGING_SSH_HOST        --body "1.2.3.4"
gh secret set STAGING_SSH_USER        --body "ubuntu"
gh secret set STAGING_SSH_PRIVATE_KEY < ~/.ssh/rudix_staging_deploy
gh secret set STAGING_APP_PATH        --body "/opt/rudix"
gh secret set STAGING_ENV_URL         --body "https://staging.getrudix.com"
gh secret set STAGING_ENV_FILE        < /path/to/staging.env
gh secret set FRONTEND_ENV_STAGING    < /path/to/frontend-staging.env

# Production
gh secret set PRODUCTION_SSH_HOST        --body "5.6.7.8"
gh secret set PRODUCTION_SSH_USER        --body "ubuntu"
gh secret set PRODUCTION_SSH_PRIVATE_KEY < ~/.ssh/rudix_production_deploy
gh secret set PRODUCTION_APP_PATH        --body "/opt/rudix"
gh secret set PRODUCTION_ENV_URL         --body "https://getrudix.com"
gh secret set PRODUCTION_ENV_FILE        < /path/to/production.env
gh secret set FRONTEND_ENV_PRODUCTION    < /path/to/frontend-production.env
gh secret set PRODUCTION_POSTGRES_BACKUP_PATH --body "/opt/backups/postgres"
gh secret set PRODUCTION_OBJECT_STORAGE_BACKUP_PATH --body "/opt/backups/object-storage"
gh secret set PRODUCTION_QDRANT_BACKUP_PATH   --body "/opt/backups/qdrant"
gh secret set PRODUCTION_BACKUP_CHECK_OK      --body "yes"

# Pinned host keys (see 6f) and Terraform state (see 6g)
gh secret set STAGING_SSH_KNOWN_HOSTS    < staging_known_hosts
gh secret set PRODUCTION_SSH_KNOWN_HOSTS < production_known_hosts
gh secret set TF_STATE_BUCKET            --body "your-state-bucket"
gh secret set TF_STATE_REGION            --body "us-east-1"
gh secret set TF_STATE_ACCESS_KEY_ID     --body "..."
gh secret set TF_STATE_SECRET_ACCESS_KEY --body "..."
# Only for an S3-compatible store (SeaweedFS, R2, Spaces):
gh secret set TF_STATE_ENDPOINT          --body "https://s3.example.com"
```

### 6f. Host Keys

Deploys connect with `StrictHostKeyChecking=yes` (`deploy/scripts/ssh_common.sh`) and
Terraform pins `host_key`, so each environment needs its host key as a secret. There is no
trust-on-first-use fallback: an empty secret fails the deploy.

```bash
# From a trusted network; add -p <port> for a non-standard port.
ssh-keyscan -t ed25519 staging.example.com > staging_known_hosts
ssh-keygen -lf staging_known_hosts
# On the server console, compare with:
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Keep the ed25519 line first: Terraform uses fields 2 and 3 of the first line
(`ssh-ed25519 AAAA...`). Update the secret whenever the server's host key changes.

### 6g. Terraform State

Terraform keeps its state in an S3 or S3-compatible bucket (`backend "s3" {}` with partial
configuration), under `rudix/staging.tfstate` and `rudix/production.tfstate`. Create the
bucket once, with versioning and encryption on and access limited to the deploy credentials,
then add the `TF_STATE_*` secrets above (`TF_STATE_ENDPOINT` only for S3-compatible stores).
`deploy/terraform/backend.hcl.example` shows the same settings for a local
`terraform init -backend-config=...`.

With persistent state, a redeploy with unchanged images, env file, and compose file is a
no-op. To force a rollout, run `terraform apply -replace=null_resource.compose_rollout` with
the same variables. Applies are serialized by the per-environment workflow concurrency group
(Terraform 1.9.8 with S3 has no lock file here), so do not apply by hand while a release runs.

---

## 7. Build the ENV File

Create a `.env` file for each environment. Start from `.env.example` and change the values below. Do **not** commit these files — paste their contents into the `STAGING_ENV_FILE` / `PRODUCTION_ENV_FILE` secrets.

`STAGING_ENV_FILE` and `PRODUCTION_ENV_FILE` are server-side environment files
used by Docker Compose for the API, workers, MCP server, and infrastructure
containers. They may contain private backend secrets. Do not put these backend
secrets in any `NEXT_PUBLIC_*` variable.

`FRONTEND_ENV_STAGING` and `FRONTEND_ENV_PRODUCTION` are separate. They are
used only while building the Next.js frontend images and may contain only
browser-safe `NEXT_PUBLIC_*` values. The release workflow writes these
deployment-owned values itself, so do not put them in the frontend env secrets:

Staging:

```env
NEXT_PUBLIC_DEPLOYMENT_ENV=staging
NEXT_PUBLIC_API_URL=https://api-staging.getrudix.com/api/v1
NEXT_PUBLIC_APP_URL=https://staging.getrudix.com
```

Production:

```env
NEXT_PUBLIC_DEPLOYMENT_ENV=production
NEXT_PUBLIC_API_URL=https://api.getrudix.com/api/v1
NEXT_PUBLIC_APP_URL=https://getrudix.com
```

Recommended `FRONTEND_ENV_STAGING` content:

```env
NEXT_PUBLIC_AUTH_PROVIDER=app
NEXT_PUBLIC_AUTH_LOGIN_URL=https://api-staging.getrudix.com/api/v1/auth/login
NEXT_PUBLIC_AUTH_REFRESH_URL=https://api-staging.getrudix.com/api/v1/auth/token/refresh
NEXT_PUBLIC_AUTH_LOGOUT_URL=https://api-staging.getrudix.com/api/v1/auth/logout
NEXT_PUBLIC_AUTH_LOCAL_FALLBACK=false
NEXT_PUBLIC_AUTH_SIGNUP_LOCAL_FALLBACK=false
NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS=false
NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE=true
NEXT_PUBLIC_CHAT_FEEDBACK_ENABLED=true
NEXT_PUBLIC_FEATURE_COLLECTIONS_ENABLED=true
NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED=true
NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED=true
```

For production, use the same public keys with `https://api.getrudix.com/api/v1`
in the auth URLs. Never set `NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN` for
deployed environments; `NEXT_PUBLIC_*` variables are readable by every browser
user.

### Generate required secrets first

```bash
# Strong random secret for APP_AUTH_SECRET
openssl rand -hex 32

# Strong random passwords for databases and queues
openssl rand -base64 24   # run once per password needed
```

### Minimum required changes from .env.example

```bash
# ── Environment ───────────────────────────────────────────────────────────────
ENVIRONMENT=production                          # or staging
API_BASE_URL=https://api.getrudix.com           # staging: https://api-staging.getrudix.com
FRONTEND_BASE_URL=https://getrudix.com          # staging: https://staging.getrudix.com
CORS_ORIGINS=https://getrudix.com               # staging: https://staging.getrudix.com

# ── Auth ──────────────────────────────────────────────────────────────────────
APP_AUTH_SECRET=<output of: openssl rand -hex 32>
AUTH_PROVIDER=app
APP_AUTH_ISSUER=rudix-app
APP_AUTH_AUDIENCE=rudix-api

# ── Database ──────────────────────────────────────────────────────────────────
POSTGRES_DB=rag_app
POSTGRES_USER=postgres
POSTGRES_PASSWORD=<strong-password>
DATABASE_URL=postgresql+asyncpg://postgres:<strong-password>@postgres:5432/rag_app

# ── Vector store ──────────────────────────────────────────────────────────────
QDRANT_URL=http://qdrant:6333              # internal Docker service name — keep as-is
QDRANT_COLLECTION=documents
QDRANT_VECTOR_SIZE=1536
QDRANT_BOOTSTRAP_COLLECTION=true

# ── Object storage ────────────────────────────────────────────────────────────
# SeaweedFS is included. Secrets: openssl rand -hex 24. Leave OBJECT_STORAGE_ENDPOINT out;
# it is only for another S3 store. Names up to 1.9 (MINIO_*) still work.
OBJECT_STORAGE_ROOT_USER=<administrator-key>
OBJECT_STORAGE_ROOT_PASSWORD=<strong-password>
OBJECT_STORAGE_ACCESS_KEY=<application-key>         # its own key: reaches only this bucket
OBJECT_STORAGE_SECRET_KEY=<another-strong-password>
OBJECT_STORAGE_BUCKET=documents
OBJECT_STORAGE_BOOTSTRAP_BUCKET=true

# ── Message queue ─────────────────────────────────────────────────────────────
RABBITMQ_DEFAULT_USER=admin
RABBITMQ_DEFAULT_PASS=<strong-password>
RABBITMQ_URL=amqp://admin:<strong-password>@rabbitmq:5672//   # internal — keep host as-is

# ── Cache ─────────────────────────────────────────────────────────────────────
# Compose builds REDIS_URL as redis://:${REDIS_PASSWORD}@redis:6379/0 for the
# api, worker, beat, and mcp services and starts Redis with --requirepass.
REDIS_PASSWORD=<output of: openssl rand -hex 32>   # URL-safe characters only

# ── Infrastructure images (pin exact tags or digests; see below) ─────────────
QDRANT_IMAGE=qdrant/qdrant@sha256:<digest>
RABBITMQ_IMAGE=rabbitmq@sha256:<digest>
# SeaweedFS is pinned in the compose file.
# Optional; defaults are redis:7 and clamav/clamav-debian:stable
# REDIS_IMAGE=redis:7
# CLAMAV_IMAGE=clamav/clamav-debian:stable

# ── LLM ──────────────────────────────────────────────────────────────────────
LLM_DEFAULT_PROVIDER=openai
EMBEDDING_DEFAULT_PROVIDER=openai
OPENAI_API_KEY=sk-...
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_LLM_MODEL=gpt-5.4-mini

# ── Features ──────────────────────────────────────────────────────────────────
FEATURE_ENABLE_EMBEDDINGS=true
FEATURE_ENABLE_LLM=true
FEATURE_ENABLE_EVALUATIONS=true
FEATURE_ENABLE_PIPELINE_EXPLORER=true
FEATURE_ENABLE_CONNECTORS=true
FEATURE_ENABLE_AGENTS=false
```

Everything else in `.env.example` can stay at its default value.
`MALWARE_SCAN_CLAMAV_HOST` is set to the bundled `clamav` service by the
staging/production compose files. The backend refuses to start in staging or
production when malware scanning is enabled and the ClamAV host is a loopback
address (`localhost`, `127.0.0.1`, `::1`, `0.0.0.0`); set
`MALWARE_SCAN_ENABLED=false` explicitly only if you accept uploads without a scan.

### Deploy env check

Right after the secrets validation, both deploy jobs run
`deploy/scripts/check_deploy_env.sh` on the env file (passed through the step's
`env:` block; values are never printed):

- `REDIS_PASSWORD` must be set and match `^[A-Za-z0-9._~-]+$`.
- `QDRANT_IMAGE` and `RABBITMQ_IMAGE` must be set and pinned: an explicit tag other than
  `latest`, or a digest. The same applies to `SEAWEEDFS_IMAGE` when it is set.
- `OBJECT_STORAGE_ROOT_PASSWORD`, `OBJECT_STORAGE_SECRET_KEY`, and `OBJECT_STORAGE_READONLY_SECRET_KEY` must not
  be a development default. `OBJECT_STORAGE_ENDPOINT` must not name the removed MinIO service.

In production any failure stops the deploy; the image checks become warnings
when the `DEPLOY_ALLOW_UNPINNED_IMAGES` variable is `true`. In staging every
finding is a warning.

### Pin the running infrastructure versions before the first deploy

Unset image variables fall back to the previous floating tags
(`qdrant/qdrant:latest`, `rabbitmq:3-management`), so pin what each host runs today instead of guessing
a version. On each server:

```bash
cd /opt/rudix
docker compose -f docker-compose.production.yml images   # or docker-compose.staging.yml
docker inspect --format '{{index .RepoDigests 0}}' "$(docker compose -f docker-compose.production.yml ps -q qdrant)"
docker inspect --format '{{index .RepoDigests 0}}' "$(docker compose -f docker-compose.production.yml ps -q rabbitmq)"
```

Put the printed `image@sha256:...` references into `QDRANT_IMAGE` and
`RABBITMQ_IMAGE` in `PRODUCTION_ENV_FILE` /
`STAGING_ENV_FILE`. Upgrade later by changing those values deliberately.

### Upgrade from a version with MinIO

The first deploy that brings SeaweedFS stops before the migrations while the old `minio_data`
volume still holds files, and the running containers stay as they are. Copy the files in a
maintenance window, then deploy again: [runbook](docs/runbooks/MINIO_TO_SEAWEEDFS.md).

The env file does not have to change. `OBJECT_STORAGE_ENDPOINT` in it is ignored inside the containers, also
when it still names the old MinIO host. Rename `MINIO_*` to `OBJECT_STORAGE_*` later, when you no
longer plan a rollback to an older image ([names](docs/10_DEPLOYMENT_DOCKER.md#names-up-to-19)).

### Maintenance window for the Redis/RabbitMQ/ClamAV rollout

The first deploy that adds `REDIS_PASSWORD` and the Redis/RabbitMQ volumes
recreates the `redis` and `rabbitmq` containers. Plan it in a maintenance window:

- In-flight Celery results and Redis rate-limit counters are lost.
- Messages queued in RabbitMQ are lost once (they are already lost on every
  recreate today; from now on `rabbitmq_data` and the fixed `hostname: rabbitmq`
  keep them across recreates).
- The first `clamav` start downloads the signature database, which can take
  several minutes (healthcheck `start_period: 300s`). The API and worker do not
  wait for it; until it is ready, uploads follow `MALWARE_SCAN_REQUIRED` and
  `MALWARE_SCAN_BYPASS_ON_UNAVAILABLE`. The final `docker compose up -d --wait`
  of the Terraform rollout does wait for every service, so that first deploy can
  take up to about 10 minutes, and it fails if ClamAV never becomes healthy.
  `clamd` holds the signature database in memory (roughly 1.5 GB, more while it
  reloads signatures), so check the host's free memory first.

---

## 8. Trigger the First Deploy

### Staging (automatic on push to main)

```bash
git push origin main
```

This triggers `release.yml` which:

1. Builds, signs (cosign keyless), and pushes the `api`, `worker`, `frontend-staging`, and
   `frontend-production` images to GHCR, with SBOM and provenance
2. Runs the integration smoke test, the image scan, the integration e2e suite, and the quality gate
3. Deploys staging with Terraform (database migrations run on the server)
4. Checks `/api/v1/health` and the public endpoints
5. Tags the deployed digests `staging-passed-<sha>`

Monitor progress at: **GitHub → Actions → Release**

### Staging (manual)

```bash
gh workflow run release.yml --field target=staging
```

### Production (release by tag)

Production deploys a version tag on `main` whose images already passed staging. Nothing is
rebuilt: the `api` and `worker` digests are exactly the staged ones.

```bash
# On a branch, after the commit to release has passed staging:
python3 scripts/bump_version.py 0.3.0 --changelog   # all version strings + CHANGELOG section
python3 scripts/bump_version.py --check
# Merge to main and wait for the staging deploy of that merge commit, then:
git tag v0.3.0 <merge-commit-sha>
git push origin v0.3.0
```

The tag run checks that the commit is on `main`, that every version string equals the tag,
and that `staging-passed-<sha>` images exist; verifies the cosign signatures; deploys;
tags the images `v0.3.0`; and creates the GitHub Release with the changelog section and
SBOMs. Re-deploying an existing version without a new tag:

```bash
gh workflow run release.yml --field target=production --field version=v0.3.0
```

Production dispatch requires `version` and never builds. Production deploy requires
approval from the reviewers you added to the `production` Environment in step 5.

---

## 9. Verify the Deployment

After the workflow completes, verify from your local machine:

```bash
# Health check
curl https://api-staging.getrudix.com/api/v1/health

# Readiness check
curl https://api-staging.getrudix.com/api/v1/ready

# Auth boundary (should return 401)
curl https://api-staging.getrudix.com/api/v1/documents
```

Then open `https://staging.getrudix.com` in a browser and log in. For
production, use `https://api.getrudix.com/api/v1/*` and `https://getrudix.com`.

---

## 10. Set Up Production Backups

The production deploy job checks that every backup path holds a recent backup
before deploying. Expected layout: one directory per store with timestamped
dumps, the newest modified within `DEPLOY_BACKUP_MAX_AGE_HOURS` (default 26 h):

```text
/opt/backups/postgres/backup-20261125.sql.gz
/opt/backups/object-storage/objects-20261125.tar.gz
/opt/backups/qdrant/documents-20261125.snapshot
```

A path may also be a single file that is overwritten on each run, or a symlink
to the latest dump (the check follows a symlinked path). Missing
paths, empty directories, and stale backups fail the deploy. Set up a cron job
on the production server:

```bash
# On the production server
sudo mkdir -p /opt/backups/postgres /opt/backups/object-storage /opt/backups/qdrant

# Example: daily Postgres dump at 2am
crontab -e
# Add:
# 0 2 * * * docker exec rudix-postgres pg_dump -U postgres rag_app | gzip > /opt/backups/postgres/backup-$(date +\%Y\%m\%d).sql.gz
```

Once each path holds a backup newer than the age limit, the `PRODUCTION_BACKUP_CHECK_OK=yes` secret tells the deploy job the backup system is active. Schedule backups at least daily so the 26-hour default always passes.

---

## 11. Set Up Accuracy Evaluation

The accuracy eval workflow (`accuracy-eval.yml`) calls your **live deployed API** to measure answer quality. It requires the app to already be deployed.

It runs **nightly at 02:00 UTC** against staging. Each run first bootstraps a managed evaluation set (`CI accuracy (managed)`) and quality gate (`CI accuracy gate (managed)`) from `ci/eval/`: it uploads the dataset documents, syncs the default and custom questions, and creates the gate, so no dataset, gate or UUID has to be made by hand (format and custom questions: `ci/eval/README.md`). Before every staging deploy, `release.yml` gates on the **latest completed nightly run** of that set (`quality-gate.yml` with `EVALUATION_RUN_ID=latest`, which finds the set and gate by name); the gate fails when no completed run exists or the newest one is older than **36 hours** (set the repository variable `QUALITY_GATE_MAX_RUN_AGE_HOURS` to change it). Without the secrets below, or before the first nightly run, the staging deploy is blocked. To bootstrap a repository before staging exists, set the repository variable `QUALITY_GATE_ALLOW_MISSING_CONFIG=true` (missing configuration becomes a warning); remove it once the first nightly run has completed.

### Steps

1. Deploy the app (steps 1–9 above)
2. Log in to the app as an admin, ideally of a dedicated CI organisation (evaluation runs search every document of the organisation, so a shared one skews the scores)
3. Go to **Admin → Service accounts** → create an account (environment `ci`) with the scopes `evaluations:run`, `evaluations:manage`, `quality_gates:run` and `documents:read` → create a token and copy the `svc_…` value
4. A service account cannot upload documents. For the first run, go to **Admin → API Keys** and create a key with `documents:write` (store it as `RUDIX_DOCUMENTS_API_TOKEN`; it can be revoked once the dataset documents are indexed, and then delete the secret too: `gh secret delete RUDIX_DOCUMENTS_API_TOKEN`), or use one API key with all five scopes as `RUDIX_API_TOKEN`
5. Add the secrets:

```bash
gh secret set RUDIX_API_BASE_URL        --body "https://api-staging.getrudix.com/api/v1"
gh secret set RUDIX_API_TOKEN           --body "svc_..."
gh secret set RUDIX_DOCUMENTS_API_TOKEN --body "rudix_..."   # first run only, optional
```

`ACCURACY_EVAL_SET_ID` and `QUALITY_GATE_ID` are optional: set them only to use an existing set or gate as is instead of the managed ones (details in `docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md`).

### Run it

```bash
gh workflow run accuracy-eval.yml --field mode=smoke
```

Run it once in `nightly` mode after setup so the first staging release has a fresh run to gate on:

```bash
gh workflow run accuracy-eval.yml --field mode=nightly
gh variable set QUALITY_GATE_MAX_RUN_AGE_HOURS --body "36"   # optional
```

---

## 12. Set Up Sentry (Optional)

```bash
gh secret set SENTRY_DSN        --body "https://...@sentry.io/..."
gh secret set SENTRY_AUTH_TOKEN --body "sntrys_..."
gh secret set SENTRY_ORG        --body "your-org-slug"
gh secret set SENTRY_PROJECT    --body "rudix"
```

Sentry releases are tagged automatically on every staging and production deploy.

---

## 13. Rollback

Roll an environment back to a released version:

```bash
gh workflow run release.yml \
  --field target=rollback \
  --field environment=production \
  --field version=v0.2.0
```

`deploy/scripts/rollback.sh <environment> <version>` resolves `api:v0.2.0`,
`worker:v0.2.0`, and `frontend-<environment>:<commit of v0.2.0>` to digests and swaps the
images on the host. It does **not** run migrations: the database stays at its current
revision, and the script prints the revision before rollback and the target image's Alembic
head.

When old code on the current schema is safe:

- Only additive migrations were applied since the target version (new tables, nullable
  columns, indexes). Check with `git diff --stat v0.2.0 -- backend/alembic/versions` and
  `alembic history -r <target head>:<current>`.
- Never downgrade automatically. If a newer migration dropped, renamed, or rewrote data,
  restore the database (and the matching file and Qdrant backups) from before the upgrade
  instead of running `alembic downgrade`.

Deprecated fallback (kept for one milestone): leave `version` empty and pass explicit image
references, for example from a prior run's `image-digests` artifact:

```bash
gh workflow run release.yml \
  --field target=rollback \
  --field environment=production \
  --field rollback_api_image=ghcr.io/owner/repo/api@sha256:... \
  --field rollback_worker_image=ghcr.io/owner/repo/worker@sha256:... \
  --field rollback_frontend_image=ghcr.io/owner/repo/frontend-production@sha256:...
```

---

## Summary Checklist

```
 Server setup
 [ ] Docker installed on staging server
 [ ] Docker installed on production server
 [ ] /opt/rudix directory created on each server

 SSH keys
 [ ] Staging deploy key generated and public key added to server
 [ ] Production deploy key generated and public key added to server

 GitHub
 [ ] staging Environment created
 [ ] production Environment created with required reviewers
 [ ] GHCR_USERNAME secret added
 [ ] GHCR_TOKEN secret added (write:packages scope)
 [ ] OPENAI_API_KEY secret added
 [ ] All STAGING_* secrets added (8 secrets, including STAGING_SSH_KNOWN_HOSTS)
 [ ] All PRODUCTION_* secrets added (12 secrets, including PRODUCTION_SSH_KNOWN_HOSTS)
 [ ] TF_STATE_* secrets added and the state bucket created (versioned, encrypted)

 ENV files
 [ ] staging.env file built with real values
 [ ] production.env file built with real values
 [ ] Both pasted into STAGING_ENV_FILE / PRODUCTION_ENV_FILE secrets

 First deploy
 [ ] Push to main → staging deploy completes
 [ ] Health check passes on staging
 [ ] Production tag pushed or manually triggered

 Optional
 [ ] Backup cron running on production server
 [ ] RUDIX_API_* secrets added for accuracy eval
 [ ] Sentry secrets added
```
