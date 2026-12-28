# Rudix

**Self-hostable Retrieval-Augmented Generation (RAG) platform for AI document Q&A, enterprise knowledge search, and internal AI assistants.**

Upload PDFs, Word documents, and text files, or [connect the tools your team already uses](#connectors), and ask questions in natural language. Rudix answers from your content, with citations that open the exact passage, confidence scores, and audit trails, instead of guessing from general model knowledge. Built with **FastAPI** and **Next.js**, backed by **Qdrant** vector search, and works with **OpenAI**, **Anthropic**, **Gemini**, or fully local/offline LLMs (**Ollama**, **vLLM**, **LiteLLM**).

[![CI](https://github.com/meghrazchi/rudix/actions/workflows/ci.yml/badge.svg)](https://github.com/meghrazchi/rudix/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE.md)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](backend)
[![Next.js](https://img.shields.io/badge/frontend-Next.js-black?logo=next.js&logoColor=white)](frontend)
[![Docker Compose](https://img.shields.io/badge/local%20dev-Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![Website](https://img.shields.io/badge/website-getrudix.com-4B32C3)](https://getrudix.com)

If you're evaluating a **RAG platform**, a **source-available ChatGPT-for-your-documents** tool, or a **self-hosted enterprise search / knowledge assistant**, this repository contains everything needed to run, understand, and extend Rudix: the backend API, frontend application, background workers, infrastructure setup, and documentation.

---

## Table of Contents

- [Why Rudix](#why-rudix)
- [Business Use Cases](#business-use-cases)
- [What Rudix Does](#what-rudix-does)
- [Main Features](#main-features)
- [Connectors](#connectors)
- [Processing Steps](#processing-steps)
- [Tech Stack](#tech-stack)
- [Repository Structure](#repository-structure)
- [Getting Started](#getting-started)
- [Useful Commands](#useful-commands)
- [Local Service URLs](#local-service-urls)
- [Deployment and CI/CD](#deployment-and-cicd)
- [Local Model Support](#local-model-support)
- [Agentic Mode Notes](#agentic-mode-notes)
- [Documentation](#documentation)
- [Security Notes](#security-notes)
- [FAQ](#faq)
- [Project Status](#project-status)
- [Contributing](#contributing)
- [License](#license)
- [Maintainers](#maintainers)

---

## Why Rudix

- ✅ **Grounded, cited answers** - a citation names the file and page and opens the passage itself, with confidence scoring to cut down on hallucinations.
- 🔐 **Self-hostable and organization-scoped** - run it on your own infrastructure with per-organization data isolation, roles, and permission-aware access control.
- 🔌 **Works with the tools you have** - read-only [connectors](#connectors) for files, wikis, tickets, code, and messages.
- 🧠 **Bring your own model** - OpenAI, Anthropic, Gemini, or fully local/offline inference via Ollama, vLLM, or LiteLLM (no cloud dependency required).
- 📊 **Built-in trust and observability** - confidence calibration, audit logs, and usage/cost analytics, not bolted on after the fact.
- 💬 **Meets people where they work** - native Slack and Microsoft Teams bot interfaces alongside the web app.

---

## Business Use Cases

- 🏢 **Internal knowledge assistant**: Answer employee questions from SOPs, policies, handbooks, and team playbooks.
- 🎧 **Support agent copilot**: Help support teams resolve tickets faster using product docs, runbooks, and release notes.
- 🛡️ **Compliance and audit evidence lookup**: Retrieve cited answers from controlled documents with audit-ready traces.
- ⚖️ **Legal and contract Q&A**: Search contracts and legal guidance to find clauses, obligations, and deadlines quickly.
- 👥 **HR policy assistant**: Provide grounded responses for onboarding, leave, benefits, and internal process questions.
- 🔧 **Operations and incident runbooks**: Assist DevOps/SRE with fast retrieval of troubleshooting and incident procedures.
- 📈 **Sales enablement search**: Query battle cards, case studies, pricing collateral, and proposal templates.
- 📑 **Procurement and vendor review**: Compare RFPs, vendor responses, and security/compliance questionnaires.
- 🔬 **Research and analyst workspace**: Explore reports and technical docs with citations and confidence indicators.
- 🧩 **Multi-tenant knowledge portals**: Offer organization-isolated document Q&A with role-based access control.
- 📊 **AI operations visibility**: Monitor ingestion, indexing, failures, latency, confidence, and usage/cost trends.
- 📈 **Privacy-aware product analytics**: Optional Matomo tracking plus admin-safe activation and feature-usage summaries.

---

## What Rudix Does

Rudix is designed for document-based AI workflows.

A typical flow looks like this:

```mermaid
flowchart LR
  subgraph ING[Ingestion Pipeline]
    U[Upload Document]
    APIU[Upload API]
    OBJ[Object Storage]
    QUEUE[Task Queue]
    WORKER[Index Worker]
    EXTRACT[Extract Text]
    CHUNK[Clean And Chunk]
    EMBED[Generate Embeddings]
    VECTOR[Store Vectors]
    META[Store Metadata]
    STATUS[Status API]

    U --> APIU --> OBJ
    APIU --> META
    APIU --> QUEUE --> WORKER --> EXTRACT --> CHUNK --> EMBED --> VECTOR
    WORKER --> META
    META --> STATUS
  end

  subgraph QRY[Query Pipeline]
    ASK[Ask Question]
    APIC[Chat API]
    QEMB[Embed Query]
    RETRIEVE[Retrieve Chunks]
    RERANK[Rerank Chunks]
    ANSWER[Generate Answer]
    RETURN[Return Answer And Citations]
    EVENTS[Store Chat Events]

    ASK --> APIC --> QEMB --> RETRIEVE --> RERANK --> ANSWER --> RETURN
    APIC --> EVENTS
    ANSWER --> EVENTS
  end

  VECTOR --> RETRIEVE
  META --> APIC
```

You can upload:

- PDF, also scanned pages (OCR), tables, and the printed text of charts
- DOCX
- TXT

Content from [connectors](#connectors) goes through the same pipeline.

---

## Main Features

**Ask and check**

- Chat with citations that open the exact passage, marked in the text and on the PDF page
- Confidence and the searched sources of an answer on request; no answer when the documents do not support one
- Relations between files: newer versions, replacements, amendments, copies, references, and attachments. Answers use the current version of a file
- Six interface languages (English, German, French, Spanish, Persian, and Arabic) and answers in the language you choose
- Slack and Microsoft Teams bots that answer with the permissions of the person who asks

**Bring in content**

- Upload with malware scan, OCR, and table and chart text extraction
- [Read-only connectors](#connectors) with scheduled syncs that follow changes and deletions
- Collections, metadata, and document versions
- Files in your own object storage: SeaweedFS is included, AWS S3 and other S3 stores work too

**Run it safely**

- Organizations separated from each other, roles, access rules, SAML single sign-on, and SCIM
- Source permissions: where a connected source tells who may read an item, new connections follow it
- Audit log, usage and cost reports, and quotas
- Evaluation: question sets, quality checks, comparison of runs, and quality gates for releases
- Processing with retries in the background, Prometheus metrics, and Grafana dashboards

**Off until you turn it on**

- Automations: repeat a question, follow a topic, or hear about changes and dates coming up
- AI Protect: watch the use of the assistant and agents, find sensitive content, and handle security issues
- Agents that use several tools for one task (see [Agentic Mode Notes](#agentic-mode-notes))
- [MCP server](docs/15_MCP_SERVER_DEPLOYMENT_MODE.md) with read-only tools for other AI applications
- Export of a whole organization and import into another installation
- Warnings when sources contradict each other
- Entities and relations in Neo4j ([graph extraction](docs/21_ENTERPRISE_GRAPH_EXTRACTION.md))

---

## Connectors

A connector brings the content of another service into Rudix. It only reads: it never changes anything at the source. An administrator signs in once and picks what to sync.

<!-- connectors:start -->

Rudix has 54 read-only connectors. Some popular ones are listed here;
**[see all 54 connectors](docs/CONNECTORS.md)**.

| Source | What can be searched |
| --- | --- |
| [Amazon S3](docs/connectors/amazon_s3.md) | Documents in one bucket or folder |
| [Confluence](docs/connectors/confluence.md) | Pages of the chosen spaces |
| [DocuSign](docs/connectors/docusign.md) | Completed envelopes and their documents |
| [Dropbox](docs/connectors/dropbox.md) | Documents in the chosen folders |
| [Figma](docs/connectors/figma.md) | Text and comments of design files |
| [GitHub](docs/connectors/github.md) | Issues, pull requests, and documentation; source code optional |
| [Google Drive](docs/connectors/google_drive.md) | Google Docs, Sheets, and Slides, and PDF, Word, and text files |
| [HubSpot](docs/connectors/hubspot.md) | Companies, deals, and tickets with their notes |
| [Jira](docs/connectors/jira.md) | Issues with comments of the chosen projects; attachments optional |
| [Microsoft SharePoint / OneDrive](docs/connectors/microsoft_sharepoint_onedrive.md) | Word, Excel, PowerPoint, PDF, and text files of the chosen sites and folders |
| [Microsoft Teams](docs/connectors/microsoft_teams.md) | Posts and replies in the chosen standard channels |
| [Notion](docs/connectors/notion.md) | Chosen pages and databases with everything below them |
| [Salesforce](docs/connectors/salesforce.md) | Knowledge articles, cases, accounts, and opportunities |
| [Slack](docs/connectors/slack.md) | Messages, threads, and files of the chosen channels |
| [Zendesk](docs/connectors/zendesk.md) | Help center articles and tickets |
| [Zoom](docs/connectors/zoom.md) | Transcripts of the cloud recordings of the person who signs in |

<!-- connectors:end -->

The page of each connector says how to set it up, what is synced, and who can find it. The connectors are tested against simulated services, not yet with real accounts, and the terms of some providers have to be checked before you offer a connector to customers. Read [Before you rely on a connector](docs/CONNECTORS.md#before-you-rely-on-a-connector).

---

## Processing Steps

The page `/rag-pipeline` shows what happened to one document, question, or quality test: each step with its status and duration, the step that failed first with its reason, and the details on request. You pick a document or one of your recent questions; there are no run numbers to type.

---

## Tech Stack

### Frontend

- Next.js
- React
- TypeScript
- Tailwind CSS
- TanStack Query
- Zustand
- React Hook Form
- Zod
- Vitest
- Playwright

### Backend

- FastAPI
- Python 3.12+
- Pydantic
- SQLAlchemy Async
- Alembic
- Celery
- OpenAI, Anthropic, and Gemini APIs
- PyMuPDF
- python-docx
- Tesseract (OCR)
- Ruff
- mypy
- pytest

### Infrastructure

- PostgreSQL
- Qdrant
- SeaweedFS
- RabbitMQ
- Redis
- Docker Compose, or Kubernetes with Helm
- Neo4j (optional)
- Rust document-processing service (optional)
- Prometheus and Grafana (optional)
- Sentry and structured logging

---

## Repository Structure

```text
.
├── backend/              # FastAPI API, services, models, workers, migrations, tests
├── frontend/             # Next.js frontend application
├── services/docproc/     # Optional Rust document-processing service
├── deploy/               # Compose, Helm, and Terraform deployment files
├── sdk/typescript/       # Types of the public API
├── docs/                 # Architecture, API, connectors, deployment, and security docs
├── docker-compose.yml    # Local infrastructure and backend runtime
├── .env.example          # Example environment configuration
├── Makefile              # Common development commands
└── README.md             # Project overview
```

---

## Getting Started

### 1. Clone the Repository

```bash
git clone https://github.com/meghrazchi/rudix.git
cd rudix
```

### 2. Create Environment File

```bash
cp .env.example .env
```

Update the required values in `.env`, especially:

```env
OPENAI_API_KEY=
APP_AUTH_SECRET=
```

### 3. Start Backend and Infrastructure

```bash
docker compose up --build
```

Or:

```bash
make up
```

This starts the API, worker, PostgreSQL, Qdrant, SeaweedFS, RabbitMQ, Redis, the malware scanner ClamAV, and the Matomo analytics stack.

### 4. Run Database Migrations

```bash
make migrate
```

There is no self-registration. For local development, create a sample organization with an admin account; its sign-in is in `backend/scripts/seed_dev.py`. Never do this on a server that others can reach.

```bash
cd backend
make install
make seed-dev
```

### 5. Start the Frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend:

```text
http://localhost:3000
```

Backend API:

```text
http://localhost:8000
```

---

## Useful Commands

### Root Commands

```bash
make up          # Start services
make up-d        # Start services in detached mode
make down        # Stop services
make logs        # View logs
make migrate     # Run database migrations
make dev         # Infra in Docker + migrations, then API, worker, beat and web on the host (Ctrl+C stops them)
make dev-down    # Stop the infrastructure containers started by make dev (data is kept)
make test        # Run backend tests
make lint        # Run backend lint checks
make check-backend   # Run backend lint + tests
make check-frontend  # Run frontend lint + typecheck + tests (single steps: npm scripts below)
make connector-check # Test every connector against its simulated service
make connector-catalog # Write docs/CONNECTORS.md and the connector table of this page anew
make check-all       # Run backend checks, frontend checks, and API type staleness check
make api-types       # Regenerate frontend types from committed openapi.json
make api-types-check # Verify generated types are up to date (used in CI)
make api-types-update # Fetch fresh openapi.json from running backend and regenerate types
make up-mcp          # Start standalone MCP server profile
make logs-mcp        # Tail MCP service logs
make up-observability # Start Prometheus & Grafana observability stack
make logs-observability # Tail Prometheus & Grafana logs
```

### Frontend Commands

```bash
cd frontend
npm run dev          # Start frontend dev server
npm run build        # Build frontend
npm run lint         # Run ESLint
npm run typecheck    # Run TypeScript checks
npm run test         # Run frontend tests
npm run test:e2e     # Run Playwright tests
```

### Backend Commands

```bash
cd backend
make install      # Install backend dependencies
make lock         # Re-resolve backend uv.lock (make lock-check verifies it)
make run-api      # Run FastAPI locally
make run-worker   # Run Celery worker locally
make run-beat     # Run Celery beat scheduler locally (exactly one instance)
make migrate      # Apply migrations
make test         # Run tests
make lint         # Run lint and type checks
```

---

## Local Service URLs

| Service                       | URL                                   |
| ----------------------------- | ------------------------------------- |
| Frontend                      | `http://localhost:3000`               |
| Backend API                   | `http://localhost:8000`               |
| MCP Server (optional profile) | `http://localhost:8010`               |
| API Health                    | `http://localhost:8000/api/v1/health` |
| Swagger UI                    | `http://localhost:8000/docs`          |
| ReDoc                         | `http://localhost:8000/redoc`         |
| OpenAPI Schema                | `http://localhost:8000/openapi.json`  |
| Object storage (S3)           | `http://localhost:9000`               |
| RabbitMQ UI                   | `http://localhost:15672`              |
| Qdrant                        | `http://localhost:6333`               |
| PostgreSQL                    | `localhost:5432`                      |
| Redis                         | `localhost:6379`                      |
| Prometheus (observability)    | `http://localhost:9090`               |
| Grafana (observability)       | `http://localhost:3001`               |

---

## Deployment and CI/CD

Rudix uses GitHub Actions for repository automation. The workflow files under `.github/workflows/` are the source of truth for maintainer-facing CI, security, release, and evaluation automation:

- `ci.yml` runs configuration validation, backend checks, frontend checks, API type verification, and build validation
- `playwright.yml` runs the standalone Playwright end-to-end suite on pull requests that touch `frontend/`, on `main`, and on demand
- `backend-postgres.yml` runs the PostgreSQL test lane (`make test-postgres`) on every push and pull request
- `accuracy-smoke.yml` runs the deterministic in-process accuracy smoke on pull requests that touch the chat pipeline, and on `main`
- `openapi-contract.yml` checks that `frontend/openapi.json` and the generated types match the backend schema
- `security.yml` runs the blocking backend (pip-audit) and frontend (`npm audit --omit=dev`) dependency audits and the Trivy filesystem scan, through the severity gate and its expiring allowlist
- `secret-scan.yml` runs gitleaks on every push and pull request (weekly full-history report)
- `image-scan.yml` scans the backend `api`/`worker` and frontend images with Trivy when image inputs change
- `codeql.yml` runs Python and TypeScript CodeQL analysis
- `release.yml` builds signed images with SBOMs on `main`, scans them, runs integration smoke, e2e, and quality gates, deploys staging, and promotes the staged digests to production when a `vX.Y.Z` tag is pushed (no rebuild), then publishes a GitHub Release; rollback takes an environment and a version
- `quality-gate.yml` runs the evaluation quality gate on demand and, from `release.yml`, on the newest nightly run before staging
- `accuracy-eval.yml` runs the accuracy evaluation gate on a nightly schedule and on demand

Rudix-hosted deployments use these exact public URLs:

| Environment | Frontend URL                   | API URL                                   |
| ----------- | ------------------------------ | ----------------------------------------- |
| Staging     | `https://staging.getrudix.com` | `https://api-staging.getrudix.com/api/v1` |
| Production  | `https://getrudix.com`         | `https://api.getrudix.com/api/v1`         |

Releases are cut by version: `python3 scripts/bump_version.py X.Y.Z --changelog` updates every
version string and moves the `[Unreleased]` changelog entries into the release section, and
`python3 scripts/bump_version.py --check` verifies they agree. After the change merges and
staging passes, push the tag `vX.Y.Z`.

For workflow details, see:

- [`docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md`](docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md)
- [`DEPLOYMENT.md`](DEPLOYMENT.md) for secrets, host keys, Terraform state, releases, and rollback

---

## Local Model Support

Rudix can route generation and embedding through any OpenAI-compatible local server such as Ollama, vLLM, or LiteLLM - no cloud dependency required.

```bash
# Start Ollama and pull a model
make up-ollama
make pull-local-model

# Set in .env
LLM_DEFAULT_PROVIDER=local
LOCAL_LLM_BASE_URL=http://ollama:11434/v1
LOCAL_LLM_MODEL=llama3.2
LOCAL_LLM_JSON_MODE_ENABLED=false
FEATURE_ENABLE_LOCAL_LLM_PROFILES=true
```

See the local model section of [`.env.example`](.env.example) for the variables and [`docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md`](docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md) for full setup instructions, security requirements, evaluation gates, and operational runbooks.

---

## Agentic Mode Notes

Chat agentic mode uses backend agent run APIs and is controlled by feature flags.

- Frontend toggle visibility: `NEXT_PUBLIC_CHAT_AGENTIC_ENABLED`
- Backend runtime gate: `FEATURE_ENABLE_AGENTS`
- Agent run endpoints:
  - `POST /api/v1/agent/runs`
  - `GET /api/v1/agent/runs/{run_id}`

If agentic mode is enabled in frontend but disabled in backend, requests can return `404` with a feature-not-available response.

---

## Documentation

[`docs/README.md`](docs/README.md) lists everything. Start here:

| Topic | Document |
| --- | --- |
| Install and configure | [Installation](docs/INSTALL.md) |
| Connect a source | [All connectors](docs/CONNECTORS.md), [operations runbook](docs/17_CONNECTOR_OPERATIONS_RUNBOOK.md), [build your own](docs/39_BUILDING_A_CONNECTOR.md) |
| How it works | [Architecture](docs/01_ARCHITECTURE_OVERVIEW.md), [RAG workflow](docs/03_RAG_WORKFLOW.md), [citations](docs/24_CITATION_PREVIEW_ARCHITECTURE.md) |
| Deploy | [Docker](docs/10_DEPLOYMENT_DOCKER.md), [Kubernetes](docs/28_KUBERNETES_HELM_DEPLOYMENT.md), [releases and rollback](DEPLOYMENT.md), [backup and recovery](docs/runbooks/README.md) |
| Secure | [Security checklist](docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md), [authorization](docs/22_AUTHORIZATION_SYSTEM.md), [identity providers](docs/30_IDENTITY_PROVIDER_SUPPORT_MATRIX.md) |
| Measure quality and cost | [Evaluation and monitoring](docs/12_EVALUATION_AND_MONITORING.md), [Prometheus and Grafana](docs/25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md), [Langfuse](docs/18_LANGFUSE_OBSERVABILITY.md) |
| Choose models | [Local models](docs/19_LOCAL_LLM_PROVIDER_INTEGRATION.md), [keys per organization](docs/36_ORGANIZATION_MODEL_KEYS.md) |
| Integrate | [Public API](docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md), [MCP server](docs/15_MCP_SERVER_DEPLOYMENT_MODE.md), [Slack and Teams bots](docs/20_COLLABORATION_BOT_INTEGRATION.md), [agents](docs/13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md) |
| Move an organization | [Export and import](docs/38_ORGANIZATION_EXPORT_IMPORT.md) |
| What changed | [Changelog](docs/CHANGELOG.md) |

Pages and components of the web app: [`frontend/README.md`](frontend/README.md). API, workers, and development: [`backend/README.md`](backend/README.md).

---

## Security Notes

Rudix is built with organization-scoped document access in mind. Protected API routes should verify authentication, organization membership, and document ownership before returning data.

Uploaded document content should be treated as untrusted input. Generated answers should be grounded only in retrieved document context, and production deployments should use strong secrets, secure environment variables, rate limits, structured logs, and monitoring.

See [`docs/SECURITY.md`](docs/SECURITY.md) and [`docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`](docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md) for more details.

---

## FAQ

**What is Rudix?**
Rudix is a self-hostable Retrieval-Augmented Generation (RAG) platform for document Q&A. You upload documents or connect other services, and Rudix answers natural-language questions about them with source citations and confidence scores.

**Is Rudix open source?**
The source code is public, but the license is not an open-source license in the strict sense: the [PolyForm Noncommercial License 1.0.0](#license) lets you use, modify, and self-host Rudix for noncommercial purposes. Commercial use requires a separate license.

**Can Rudix run fully offline / without OpenAI?**
Yes. Rudix supports fully local, offline inference through any OpenAI-compatible server - Ollama, vLLM, or LiteLLM - for both generation and embeddings, with no cloud dependency required. See [Local Model Support](#local-model-support).

**How is Rudix different from LangChain or LlamaIndex?**
LangChain and LlamaIndex are libraries/frameworks you build an application on top of. Rudix is a complete, deployable application - backend API, frontend UI, background workers, auth, and infrastructure included - ready to run with `docker compose up`.

**Does Rudix support multi-tenant / multi-organization deployments?**
Yes. Rudix is organization-scoped by design, with per-organization data isolation, role-based access control, and permission-aware document retrieval.

**What document types does Rudix support?**
You can upload PDF, DOCX, and TXT files, with OCR for scanned pages. Connectors also bring in pages, tickets, messages, and records. See [What Rudix Does](#what-rudix-does).

**Which services can I connect?**
See [Connectors](#connectors) and the [full list](docs/CONNECTORS.md).

**Can I use Rudix from Slack or Microsoft Teams?**
Yes. Rudix includes native Slack and Microsoft Teams bot interfaces with mapped-user permissions, in addition to the web app.

---

## Project Status

The version in this repository is `1.0.0`. Newer work is under **Unreleased** in the [changelog](docs/CHANGELOG.md), among it the connectors, exact citations, relations between files, automations, evaluation runs, and AI Protect.

What is not proven yet is said where it matters: the connectors have not been tried with real accounts, and the results that need a staging or production system are listed as open in the [release readiness record](docs/roadmap/V1_0_0_RELEASE_READINESS.md). The [roadmap](docs/26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md) shows what is planned.

---

## Contributing

Contributions are welcome.

Before opening a pull request, run the relevant checks:

```bash
cd backend
make lint
make test
```

```bash
cd frontend
npm run typecheck
npm run lint
npm run test
```

For contribution guidelines, see:

- [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md)
- [`docs/CODE_OF_CONDUCT.md`](docs/CODE_OF_CONDUCT.md)

If Rudix is useful to you, consider starring the repository - it helps others discover the project.

---

## License

This project is licensed under the **PolyForm Noncommercial License 1.0.0**.

Copyright 2026 Behzad Meghrazchi

You may use, copy, modify, and distribute this software for **noncommercial purposes only**. Commercial use - including use by companies, in paid products or services, SaaS/hosted deployments, or for consulting - requires a separate commercial license from the copyright holder.

For commercial licensing inquiries, contact the project owner.

See [`LICENSE.md`](LICENSE.md) for the full terms, or visit the [PolyForm Noncommercial License 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0).

---

## Maintainers

Maintained by **Behzad Meghrazchi**.
