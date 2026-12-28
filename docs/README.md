# Documentation Index

This repository keeps `README.md` at the root and all other documentation under `docs/`.

## Architecture and Implementation

1. [01_ARCHITECTURE_OVERVIEW.md](./01_ARCHITECTURE_OVERVIEW.md)
2. [02_PRODUCTION_STACK.md](./02_PRODUCTION_STACK.md)
3. [03_RAG_WORKFLOW.md](./03_RAG_WORKFLOW.md)
4. [04_COMPONENT_DIAGRAMS.md](./04_COMPONENT_DIAGRAMS.md)
5. [05_SEQUENCE_DIAGRAMS.md](./05_SEQUENCE_DIAGRAMS.md)
6. [06_DATABASE_SCHEMA.md](./06_DATABASE_SCHEMA.md)
7. [07_API_DESIGN.md](./07_API_DESIGN.md)
8. [08_SERVICE_IMPLEMENTATION_GUIDE.md](./08_SERVICE_IMPLEMENTATION_GUIDE.md)
9. [09_FRONTEND_UI_DESIGN.md](./09_FRONTEND_UI_DESIGN.md)
10. [10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md)
11. [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md)
12. [12_EVALUATION_AND_MONITORING.md](./12_EVALUATION_AND_MONITORING.md)
13. [13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md](./13_AGENTIC_ARCHITECTURE_AND_CAPABILITY_MODEL.md)
14. [14_GITHUB_ACTIONS_CI_CD_PIPELINE.md](./14_GITHUB_ACTIONS_CI_CD_PIPELINE.md)
15. [15_MCP_SERVER_DEPLOYMENT_MODE.md](./15_MCP_SERVER_DEPLOYMENT_MODE.md) - MCP architecture (Mermaid), deployment, tools/resources/prompts
16. [16_CONNECTOR_PLATFORM.md](./16_CONNECTOR_PLATFORM.md)
17. [17_CONNECTOR_OPERATIONS_RUNBOOK.md](./17_CONNECTOR_OPERATIONS_RUNBOOK.md)
18. [18_LANGFUSE_OBSERVABILITY.md](./18_LANGFUSE_OBSERVABILITY.md)
19. [19_LOCAL_LLM_PROVIDER_INTEGRATION.md](./19_LOCAL_LLM_PROVIDER_INTEGRATION.md)
20. [20_COLLABORATION_BOT_INTEGRATION.md](./20_COLLABORATION_BOT_INTEGRATION.md)
21. [21_ENTERPRISE_GRAPH_EXTRACTION.md](./21_ENTERPRISE_GRAPH_EXTRACTION.md) - Entity/relation extraction, GraphRAG, Neo4j schema, configuration, troubleshooting
22. [22_AUTHORIZATION_SYSTEM.md](./22_AUTHORIZATION_SYSTEM.md) - Authorization model, enforcement paths, and permission boundaries
23. [23_TRUST_PANEL_OBSERVABILITY.md](./23_TRUST_PANEL_OBSERVABILITY.md) - Trust panel metrics, analytics endpoint, and how to use them to improve answer quality
24. [24_CITATION_PREVIEW_ARCHITECTURE.md](./24_CITATION_PREVIEW_ARCHITECTURE.md) - Citation preview drawer architecture, API contract, permission behavior, observability, and test fixtures
25. [25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md](./25_PROMETHEUS_GRAFANA_OBSERVABILITY_PLAN.md) - Prometheus and Grafana metrics, dashboards, exporters, and SLO alerts (development overlay and `0.8.0` deploy configuration implemented; staging verification is an operator step)
26. [26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md](./26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md) - Release train from `0.1.0` to `1.0.0` (`0.2.0` to `0.9.0` implemented on `develop`, not tagged), product-area version map, flag graduation, performance targets, and open decisions
27. [27_INGESTION_AND_WORKERS_RUNBOOK.md](./27_INGESTION_AND_WORKERS_RUNBOOK.md) - Staged ingestion chain, queues, resume and reaper, transactional outbox, failed stage retry, worker tenant binding
28. [28_KUBERNETES_HELM_DEPLOYMENT.md](./28_KUBERNETES_HELM_DEPLOYMENT.md) - Kubernetes Helm chart (`deploy/helm/rudix`): layout and conventions, values ownership, secrets from an existing Secret, rendering and linting; edge and ingress, data stores and backups, stateless replicas and shutdown, metrics and alerting, tracing, workloads and autoscaling, database replica and pooler, and secrets and runtime configuration (`0.8.0`)
29. [29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md) - Public API for integrators: API keys and service accounts, quickstart, pagination, rate limits, error codes, versioning and deprecation (`Deprecation`/`Sunset` headers), the generated public OpenAPI document and TypeScript SDK types (`0.9.0`)
30. [30_IDENTITY_PROVIDER_SUPPORT_MATRIX.md](./30_IDENTITY_PROVIDER_SUPPORT_MATRIX.md) - Supported identity providers for SAML and SCIM: matrix template (every entry not yet verified), what Rudix requires, staging procedure, how to record a result, limitations (`0.9.0`)
31. [31_SECURITY_REVIEW_1_0_0.md](./31_SECURITY_REVIEW_1_0_0.md) - Internal security review for `1.0.0`: scope and method, severity scale, findings table (no exploitable detail for open findings), per-area sections, external penetration test as an operator step (`1.0.0`)
32. [32_UPGRADE_0_9_TO_1_0.md](./32_UPGRADE_0_9_TO_1_0.md) - Upgrade guide to `1.0.0`, cumulative from `0.1.0` (no `0.x` release was deployed): preparation, configuration changes, migrations, removed behaviour, post-upgrade checks (`1.0.0`)

Number 33 is not used.

34. [34_CHUNKING_OBSERVABILITY.md](./34_CHUNKING_OBSERVABILITY.md) - Chunking strategies, rollout controls, and runbook (moved from `16_`)
35. [35_MULTILINGUAL_DOCUMENTATION_HELP_ROLLOUT.md](./35_MULTILINGUAL_DOCUMENTATION_HELP_ROLLOUT.md) - Multilingual UI locales, language-aware RAG, OCR guidance, support playbook, and QA checklist (moved from `23_`)
36. [36_ORGANIZATION_MODEL_KEYS.md](./36_ORGANIZATION_MODEL_KEYS.md) - Organization-owned model keys: architecture, threat model, key-ring rotation runbook, operator settings, and rollout
37. [37_DOCPROC_SERVICE.md](./37_DOCPROC_SERVICE.md) - Rust document-processing service (1.5.0): architecture, API, security, limits, operations, and parity method
38. [38_ORGANIZATION_EXPORT_IMPORT.md](./38_ORGANIZATION_EXPORT_IMPORT.md) - Organization export and import (1.7.0): archive format, compatibility policy, operator runbook, what is and is not transferred, identity rules, security
39. [39_BUILDING_A_CONNECTOR.md](./39_BUILDING_A_CONNECTOR.md) - Building a connector: package layout, items, access, sign-in, tests

## Connectors

What each connector reads, who can see it, how to set it up, and what is not yet proven:

- [Aha!](./connectors/aha.md)
- [Airtable](./connectors/airtable.md)
- [Amazon S3](./connectors/amazon_s3.md)
- [Asana](./connectors/asana.md)
- [Azure Blob Storage](./connectors/azure_blob_storage.md)
- [Azure DevOps](./connectors/azure_devops.md)
- [Basecamp](./connectors/basecamp.md)
- [Bitbucket](./connectors/bitbucket.md)
- [Box](./connectors/box.md)
- [Canva](./connectors/canva.md)
- [ClickUp](./connectors/clickup.md)
- [Coda](./connectors/coda.md)
- [Confluence](./connectors/confluence.md)
- [Contentful](./connectors/contentful.md)
- [Discourse](./connectors/discourse.md)
- [DocuSign](./connectors/docusign.md)
- [Dropbox](./connectors/dropbox.md)
- [Egnyte](./connectors/egnyte.md)
- [Figma](./connectors/figma.md)
- [Freshdesk](./connectors/freshdesk.md)
- [Freshservice](./connectors/freshservice.md)
- [Front](./connectors/front.md)
- [GitBook](./connectors/gitbook.md)
- [GitHub](./connectors/github.md)
- [GitLab](./connectors/gitlab.md)
- [Gong](./connectors/gong.md)
- [Google Cloud Storage](./connectors/google_cloud_storage.md)
- [Guru](./connectors/guru.md)
- [Help Scout](./connectors/help_scout.md)
- [HubSpot](./connectors/hubspot.md)
- [Intercom](./connectors/intercom.md)
- [Jira](./connectors/jira.md)
- [Linear](./connectors/linear.md)
- [Microsoft Dynamics 365](./connectors/dynamics_365.md)
- [Microsoft Teams](./connectors/microsoft_teams.md)
- [Miro](./connectors/miro.md)
- [monday.com](./connectors/monday.md)
- [Notion](./connectors/notion.md)
- [Pipedrive](./connectors/pipedrive.md)
- [Productboard](./connectors/productboard.md)
- [Salesforce](./connectors/salesforce.md)
- [ServiceNow](./connectors/servicenow.md)
- [Shortcut](./connectors/shortcut.md)
- [Slack](./connectors/slack.md)
- [Smartsheet](./connectors/smartsheet.md)
- [Stack Overflow Internal](./connectors/stack_overflow.md)
- [Trello](./connectors/trello.md)
- [Web pages](./connectors/web_pages.md)
- [Wrike](./connectors/wrike.md)
- [Zendesk](./connectors/zendesk.md)
- [Zoho CRM](./connectors/zoho_crm.md)
- [Zoom](./connectors/zoom.md)

Tests: [what is tested for each connector](./connectors/TEST_COVERAGE.md) without any account, and an
[optional live check](./connectors/LIVE_CHECK.md) with a real one.

## Architecture Decision Records

- [adr/README.md](./adr/README.md) - Index of decision records
- [adr/0001-chat-first-white-app-ui.md](./adr/0001-chat-first-white-app-ui.md) - Chat-first, white, minimal application UI
- [adr/0002-seaweedfs-object-storage.md](./adr/0002-seaweedfs-object-storage.md) - SeaweedFS as the bundled object storage

## Roadmap Specs (`0.2.0` to `0.9.0` implemented on `develop`, not tagged; `1.0.0` in progress)

- [roadmap/PAGE_CONSISTENCY_PLAN.md](./roadmap/PAGE_CONSISTENCY_PLAN.md) - One way of working on every page: page kinds, rules, evaluation pages, work packages
- [roadmap/APP_UI_REDESIGN_PLAN.md](./roadmap/APP_UI_REDESIGN_PLAN.md) - Application redesign: rules, navigation, dashboards, work packages
- [roadmap/V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md](./roadmap/V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md) - User pages in detail
- [roadmap/V1_6_0_ADMIN_CONSOLE_PAGES.md](./roadmap/V1_6_0_ADMIN_CONSOLE_PAGES.md) - Every admin page in detail
- [roadmap/00_AUDIT_BASELINE.md](./roadmap/00_AUDIT_BASELINE.md) - Feature catalogue and audit findings at `0.1.0`
- [roadmap/01_EXECUTION_PLAN.md](./roadmap/01_EXECUTION_PLAN.md) - How the roadmap is run: roles, branch and merge process, status, and what blocks each version
- [roadmap/V0_2_0_CORRECTNESS_AND_SAFETY.md](./roadmap/V0_2_0_CORRECTNESS_AND_SAFETY.md)
- [roadmap/V0_2_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_2_0_IMPLEMENTATION_PLAN.md) - File-level steps, merge order, and tests for `0.2.0`
- [roadmap/V0_3_0_TEST_AND_RELEASE_FOUNDATION.md](./roadmap/V0_3_0_TEST_AND_RELEASE_FOUNDATION.md)
- [roadmap/V0_3_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_3_0_IMPLEMENTATION_PLAN.md) - File-level steps, shared-file owners, and contracts for `0.3.0`
- [roadmap/V0_3_0_LOAD_BASELINE.md](./roadmap/V0_3_0_LOAD_BASELINE.md) - Load-test baseline template for `0.3.0` (not yet measured)
- [roadmap/V0_4_0_DATA_LAYER_PERFORMANCE.md](./roadmap/V0_4_0_DATA_LAYER_PERFORMANCE.md)
- [roadmap/V0_4_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_4_0_IMPLEMENTATION_PLAN.md) - File-level steps, migration chain, shared-file owners, and contracts for `0.4.0`
- [roadmap/V0_5_0_CHAT_PIPELINE_AND_STREAMING.md](./roadmap/V0_5_0_CHAT_PIPELINE_AND_STREAMING.md)
- [roadmap/V0_5_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_5_0_IMPLEMENTATION_PLAN.md) - Work packages, chains, shared-file anchors, and cross-chain contracts for `0.5.0`
- [roadmap/V0_6_0_INGESTION_AND_WORKERS.md](./roadmap/V0_6_0_INGESTION_AND_WORKERS.md)
- [roadmap/V0_6_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_6_0_IMPLEMENTATION_PLAN.md) - Work packages, chains, migration chain, shared-file anchors, and cross-chain contracts for `0.6.0`
- [roadmap/V0_7_0_FRONTEND_PERFORMANCE.md](./roadmap/V0_7_0_FRONTEND_PERFORMANCE.md)
- [roadmap/V0_7_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_7_0_IMPLEMENTATION_PLAN.md) - Work packages, chains, shared-file anchors, measured bundle baseline, and cross-chain contracts for `0.7.0`
- [roadmap/V0_8_0_PRODUCTION_INFRASTRUCTURE.md](./roadmap/V0_8_0_PRODUCTION_INFRASTRUCTURE.md)
- [roadmap/V0_8_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_8_0_IMPLEMENTATION_PLAN.md) - Decisions taken, work packages, chains, shared-file anchors, contracts, operator steps, and staging-only exit criteria for `0.8.0`
- [roadmap/V0_9_0_PRODUCT_COMPLETENESS.md](./roadmap/V0_9_0_PRODUCT_COMPLETENESS.md)
- [roadmap/V0_9_0_IMPLEMENTATION_PLAN.md](./roadmap/V0_9_0_IMPLEMENTATION_PLAN.md) - Decisions taken, nine work packages in five chains, migration chain, shared-file anchors, contracts, operator steps, and staging-only exit criteria for `0.9.0`
- [roadmap/V1_0_0_GENERAL_AVAILABILITY.md](./roadmap/V1_0_0_GENERAL_AVAILABILITY.md)
- [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md) - Decisions taken (removals and what is kept), nine work packages in five chains, two migrations, shared-file anchors, contracts, operator steps, and operator-only exit criteria for `1.0.0`
- [roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md](./roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md) - Performance sign-off results template for `1.0.0`: section 4.6 targets, 24-hour soak, failure injection (not yet measured)
- [roadmap/V1_0_0_RELEASE_READINESS.md](./roadmap/V1_0_0_RELEASE_READINESS.md) - Release-readiness checklist for `1.0.0`: every exit criterion with its evidence or `operator: not yet done`
- [roadmap/V1_X_ROADMAP_OVERVIEW.md](./roadmap/V1_X_ROADMAP_OVERVIEW.md) - Planned post-`1.0.0` releases (`1.1.0` to `1.9.0`): release map, order, shared rules, cross-release contracts, and open owner decisions
- [roadmap/V1_1_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_1_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.1.0-org-model-keys` (pending merge to `develop`): organization-owned model keys (OpenAI, Anthropic, Gemini), owner-only access, per-organization tracing and cost
- [roadmap/KNOWLEDGE_GRAPH_PLAN.md](./roadmap/KNOWLEDGE_GRAPH_PLAN.md) - Relations between files in PostgreSQL and their use in answers: defects, measurements before and after, design, defaults, limits
- [roadmap/V1_2_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_2_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.2.0-token-efficiency` (pending merge to `develop`; defaults unchanged pending measured gates): token efficiency and answer accuracy for chat (measurement, reranker, prompt caching, caches, evaluation gates)
- [roadmap/V1_2_0_TOKEN_BASELINE.md](./roadmap/V1_2_0_TOKEN_BASELINE.md) - Token and cost per chat stage, recorded by `backend/scripts/token_baseline_report.py` (not recorded yet)
- [roadmap/V1_2_0_ROLLOUT.md](./roadmap/V1_2_0_ROLLOUT.md) - Record of every 1.2.0 default, its gate result, and the rollout procedure (no default changed yet)
- [roadmap/TOKEN_EFFICIENCY_PLAN.md](./roadmap/TOKEN_EFFICIENCY_PLAN.md) - Token use of chat, agents and graph extraction: offline measurements per stage and switch, token profiles (`TOKEN_PROFILE`), decisions, rejected ideas, and what still needs a real-model evaluation
- [roadmap/V1_3_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_3_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.3.0-agentic-tools` (pending merge to `develop`; defaults unchanged pending measured gates): agentic tool calling with guardrails, audit, observability, caching, and agent evaluation
- [roadmap/V1_3_0_ROLLOUT.md](./roadmap/V1_3_0_ROLLOUT.md) - Record of every 1.3.0 agent switch, its default, and the rollout and rollback procedure (`plan` stays the default)
- [roadmap/V1_4_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_4_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.4.0-document-relations` (pending merge to `develop`; graph stays off by default, expansion default unchanged): document relationship graph in Neo4j (data model, sync, permission-safe reads, API)
- [roadmap/V1_4_0_ROLLOUT.md](./roadmap/V1_4_0_ROLLOUT.md) - Record of every 1.4.0 graph switch, its default, the rollout and rollback procedure, and what is not yet verified on a live Neo4j
- [roadmap/V1_5_0_INGEST_BASELINE.md](./roadmap/V1_5_0_INGEST_BASELINE.md) - Measured per-stage baseline of the Python ingestion path on the synthetic parity corpus (R15-01), with findings that confirm or correct the stage ranking, and the after-state (R15-08)
- [roadmap/V1_5_0_OCR_PARITY.md](./roadmap/V1_5_0_OCR_PARITY.md) - OCR parity of the Rust service against the Python goldens and page throughput by pool size (R15-04), with the procedures still to run where PDFium is installed
- [roadmap/V1_5_0_PDF_PARITY.md](./roadmap/V1_5_0_PDF_PARITY.md) - PDF extraction parity of the Rust service against the Python goldens (blocks, tables, downstream chunks and page numbers), analysis throughput, routing reasons (R15-05), with the procedures still to run where PDFium is installed
- [roadmap/V1_5_0_TEXT_PARITY.md](./roadmap/V1_5_0_TEXT_PARITY.md) - Exact parity of the Rust text operations (cleaning, language, DLP counts, six chunking strategies) with the Python stages, generated DLP patterns, and local CPU timing (R15-06), with the staging soak as a procedure
- [roadmap/V1_5_0_ROLLOUT.md](./roadmap/V1_5_0_ROLLOUT.md) - Rollout of the docproc stage engines (R15-08): order, shadow and rust soaks, Prometheus gates, worker pool sizing, KEDA autoscaling, image deployment and rollback
- [roadmap/V1_5_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_5_0_IMPLEMENTATION_PLAN.md) - Planned: Rust document-processing service (OCR, PDF extraction, chunking), parity method, rollout
- [roadmap/V1_6_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_6_0_IMPLEMENTATION_PLAN.md) - Planned: UI/UX redesign (inventory, information architecture, page-by-page delivery)
- [roadmap/V1_7_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_7_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.7.0-org-portability` (pending merge to `develop`; full export flag and import API off by default): organization export and import between instances, with implementation notes
- [roadmap/INGESTION_THROUGHPUT_PLAN.md](./roadmap/INGESTION_THROUGHPUT_PLAN.md) - Ingestion throughput: end-to-end benchmark, measurements before and after, decisions, rejected options
- [roadmap/V1_6_0_UI_INVENTORY.md](./roadmap/V1_6_0_UI_INVENTORY.md) - Generated inventory of every route with navigation entry, roles, permissions and flags (R16-01); regenerate with `npm run inventory:routes`
- [roadmap/V1_6_0_UI_FINDINGS.md](./roadmap/V1_6_0_UI_FINDINGS.md) - Per-role walkthrough findings (from code) and task lists per role (R16-01)
- [roadmap/V1_6_0_INFORMATION_ARCHITECTURE.md](./roadmap/V1_6_0_INFORMATION_ARCHITECTURE.md) - PROPOSAL (not accepted, not implemented): user and admin navigation groups, per-role tree, settings model, naming rules, redirect map (R16-02)
- [roadmap/V1_9_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_9_0_IMPLEMENTATION_PLAN.md) - Implemented on `feat/v1.9.0-ai-protect`, all flags off: AI Protect (activity events, detection policies, security issues with threat timelines, agent insights, data scan policies and findings, outbound content checks)
- [roadmap/V1_9_0_DETECTION_BASELINE.md](./roadmap/V1_9_0_DETECTION_BASELINE.md) - Precision, recall, and known errors of the AI Protect detectors on a small synthetic replay set, with the measured time of the outbound check
- [roadmap/V1_9_0_ROLLOUT.md](./roadmap/V1_9_0_ROLLOUT.md) - AI Protect flags and defaults, rollout and rollback, privacy and works council notes, and what is not verified yet
- [roadmap/CONNECTOR_EXPANSION_PLAN.md](./roadmap/CONNECTOR_EXPANSION_PLAN.md) - Proposed: source permissions, then Slack, GitHub, Jira, Microsoft Teams, and Salesforce connectors
- [roadmap/AGENT_AUTOMATIONS_PLAN.md](./roadmap/AGENT_AUTOMATIONS_PLAN.md) - Backend of the first release built (flag off), pages planned: ready-made automations for users and admins (jobs, catalogue, user experience, safety, cost, work packages, owner decisions)
- [roadmap/AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md](./roadmap/AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md) - Engine, change list, data model, and API of the automations, with "API for the pages" (T10)

## Setup and Operations

- [INSTALL.md](./INSTALL.md)
- [runbooks/README.md](./runbooks/README.md): runbook index and format (0.8.0)
- [runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md)
- [runbooks/RESTORE_DRILL_LOG.md](./runbooks/RESTORE_DRILL_LOG.md)
- [runbooks/DR_HOST_OR_REGION_LOSS.md](./runbooks/DR_HOST_OR_REGION_LOSS.md)
- [runbooks/DR_DATABASE_CORRUPTION.md](./runbooks/DR_DATABASE_CORRUPTION.md)
- [runbooks/DR_VECTOR_INDEX_LOSS.md](./runbooks/DR_VECTOR_INDEX_LOSS.md)
- [runbooks/DR_BROKER_LOSS.md](./runbooks/DR_BROKER_LOSS.md)
- [runbooks/DR_CREDENTIAL_COMPROMISE.md](./runbooks/DR_CREDENTIAL_COMPROMISE.md)
- [runbooks/MINIO_TO_SEAWEEDFS.md](./runbooks/MINIO_TO_SEAWEEDFS.md): copy the files of an older installation, check, rollback
- [runbooks/SUPPORT_AND_INCIDENT_PROCESS.md](./runbooks/SUPPORT_AND_INCIDENT_PROCESS.md): severity levels, intake, roles, status page updates, escalation, postmortem, on-call rota (1.0.0)

## Collaboration and Governance

- [CONTRIBUTING.md](./CONTRIBUTING.md)
- [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md)
- [SECURITY.md](./SECURITY.md)
- [CHANGELOG.md](./CHANGELOG.md)
- [DOCUMENTATION_STANDARDS.md](./DOCUMENTATION_STANDARDS.md)

## Standards and Templates

- [DOCUMENT_TEMPLATE.md](./DOCUMENT_TEMPLATE.md)
- [DOCUMENT_REVIEW_CHECKLIST.md](./DOCUMENT_REVIEW_CHECKLIST.md)
