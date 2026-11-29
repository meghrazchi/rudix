# v1.0.0 — Detailed Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Implemented on `develop` (all nine packages merged; see section 12)
- `Last Updated`: 2026-11-28
- `Related Docs`: [V1_0_0_GENERAL_AVAILABILITY.md](./V1_0_0_GENERAL_AVAILABILITY.md),
  [V0_9_0_IMPLEMENTATION_PLAN.md](./V0_9_0_IMPLEMENTATION_PLAN.md),
  [01_EXECUTION_PLAN.md](./01_EXECUTION_PLAN.md),
  [../26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md](../26_VERSIONED_ROADMAP_AND_RELEASE_PLAN.md),
  [../07_API_DESIGN.md](../07_API_DESIGN.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [../29_PUBLIC_API_AND_DEPRECATION_POLICY.md](../29_PUBLIC_API_AND_DEPRECATION_POLICY.md)

## 1. Purpose

Turn the `1.0.0` spec (`R10-01` to `R10-06`), the known limitations in the `0.9.0` Status
section, the deprecations recorded in the `0.2.0` to `0.9.0` plans, and the MFA-key gap in the
deploy tooling into nine work packages with exact files, shared-file anchors, migrations,
tests, and owners. Every reference was read on `develop` at `e3b6090f` (`0.2.0` to `0.9.0`
merged, none tagged or deployed). Line numbers drift; search for the quoted symbol.

`1.0.0` adds no features. It freezes the public contract, removes what is due, reviews
security, and aligns the documentation with the code. Evidence rule: no latency, soak,
failover, RPO, RTO, drill, or penetration-test result is written down unless the command
that produced it ran. Load, soak, failure injection, drills, staging, and the external
review are operator steps (section 8).

## 2. Decisions taken

The owner asked for the roadmap to run to the end, taking the recommended option where a
decision is open.

| Decision | Option taken | Why | Fallback that remains |
|---|---|---|---|
| Tag and push | None in the repository. The `v1.0.0` tag, pushing, merging to `main`, and making checks required (branch protection) are operator steps | Owner rule | — |
| Version strings | Planned to stay `0.1.0` until the tag; changed on 2026-11-29 at the owner's request: `scripts/bump_version.py 1.0.0 --changelog` ran on `develop` (the tag itself stays an operator step); D2 adds the public document and `sdk/typescript/package.json` to its targets | No `0.x` bump ever ran; the tag is the release act | — |
| Contract (`R10-01`) | The 1.0 contract is the public document only: `docs/api/contract/openapi.public.v1.json`. Internal and admin routes keep "may change" (docs/29) | The public set is what integrators depend on | `frontend/openapi.json` stays checked by the existing exact-match check |
| Breaking-change check | In-repo Python, standard library only: `app/api/contract_compat.py` and `scripts/check_api_compat.py`, tested, run by a new CI job "API breaking-change check" and by `make test` | Spec; no dependency approved | — |
| Snapshot refresh | Only additive differences; the release integrator re-snapshots once after the last merge with `--write-baseline` (refused when the check fails) | Later packages add fields and aliases | — |
| Naming fixes | Additive: canonical name plus the old name as a deprecated alias (OpenAPI `deprecated`, `Deprecation` and `Link` headers through `app/core/deprecation.py`, no `Sunset`: removal only in `/api/v2`). Nothing is renamed away; operation ids, status codes, and error codes are frozen as they are | After 1.0 a rename needs `/api/v2` | Document instead of alias where an alias adds nothing |
| Removal rule (`R10-02`) | Remove only when all hold: deprecated with a note in an earlier release; at least one release since; frontend, SDK, bots, MCP adapter and tests no longer use it (search recorded in the brief); replacement exists. Otherwise keep, note a removal version, record why | Owner rule | — |
| `?token=` on `/chat/ws` | **Removed** (deprecated `0.2.0`, off by default `0.5.0`, frontend ticket-only since `0.5.0`, no bot or MCP client opens the socket). `CHAT_WS_ALLOW_QUERY_TOKEN` is ignored with one startup warning | All four conditions hold | `?ticket=` and the `Authorization` header |
| `CHAT_PIPELINE_V2` | **Removed** (no effect since `0.5.0`); a set value logs one startup warning | All four hold; no organisation override exists | — |
| Two 501 scaffolds | **Kept** until their published `Sunset` (2027-03-01); removal in the first release after that date (`1.1.0`). Their unused frontend clients are removed | 0.9.0 sent `Sunset: 2027-03-01`, which docs/29 defines as the earliest removal date | — |
| `detail` error alias | **Kept** for all of `/api/v1`, marked deprecated in the public document; removal only in `/api/v2` | The frontend normaliser falls back to it and 183 backend assertions read it; after the freeze removal is breaking | — |
| `NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ` | **Kept**, removal `1.1.0` | 18 Playwright specs seed `rudix.session.v1`; no release was ever deployed, so users have had no transition | — |
| Flags deprecated in `0.9.0` | **Kept**, removal `1.1.0`: the seven `FEATURE_ENABLE_*`, `SSO_CALLBACK_TOKEN_IN_URL`, `NEXT_PUBLIC_SENTRY_CLIENT=legacy` | Not one release old | — |
| Organisation overrides | Nothing with a per-organisation override is removed | Owner rule | — |
| Data removal | No Alembic migration and nothing automatic: `partition_table.py drop-legacy` and a guarded `vector_index.py drop-retired`, both dry-run by default, with row-count and freshness comparison and a confirmation flag; runbook entries | Irreversible | Keep the old data |
| Security review (`R10-04`) | Internal review in two Opus packages (B2, C1); findings in `docs/31_SECURITY_REVIEW_1_0_0.md` with no exploitable detail for open issues; critical and high fixed with regression tests; medium and low listed with owner and version | Spec | External penetration test: operator |
| SAML signatures | Replace in-house XML signature verification with `signxml` (pinned exact version, pure Python; needs `lxml` and `cryptography`, both already locked). Every 0.9.0 check stays | 0.9.0 plan recommendation; no system `xmlsec` | If `uv lock` or the transitive pins fail here: keep the in-house code, harden it against the same new tests, record the open decision |
| Performance and operations (`R10-03`, `R10-05`) | Repository holds scenarios, templates, checklists, probe wiring, and process docs; no figure is written | Needs the production topology | — |
| Status page probes | Wired behind `STATUS_PAGE_PROBES_ENABLED=false`; `GET /status` shape unchanged | Default keeps current behaviour | Incident-only status, as today |
| Default flips waiting for staging | None in this release (RLS `strict`, quorum queues, worker agent runs, retrieval defaults, realtime, hint cookie, route gate) | No staging evidence | Listed in the readiness checklist |
| Migrations | Two, both in B1 | Known-limitation fixes need columns | — |
| Package count | Nine (execution plan says eight; `0.7.0` to `0.9.0` used nine) | Six items plus carried defects | — |

## 3. Plan check: what the code confirmed or changed

| Item | Result |
|---|---|
| R10-01 | **Changed.** `docs/api/openapi.public.json` has 15 paths (21 operations); `info.version` is `0.1.0`; no snapshot or compatibility check exists, only exact-match `--check`. Search parameters differ (`filename_query`, `name_query`, `search`); collection lists return `items` and `total` without `limit` and `offset`; public collection operations cannot be called with an API key (no scope maps to `collections:*`); operation ids are FastAPI defaults (frozen as is). |
| R10-02 | **Changed.** `?token=` sits behind `chat_ws_allow_query_token` (`app/application/chat/ws_auth.py`); the frontend is ticket-only (`src/lib/chat-ws-auth.ts`). `CHAT_PIPELINE_V2` only drives a warning in `core/lifespan.py`. The scaffolds are `internal` with `Sunset 2027-03-01` (`core/deprecation.py`); `createChatMessage` and `createUploadUrl` in `src/lib/api/{chat,documents}.ts` have no callers. `detail` is read by `src/lib/api/errors.ts` and 65 backend test files. docs/11 still says the legacy session read was removed in `0.8.0`. |
| R10-02 data | **Changed.** No partition conversion has run (`0.4.0` deferred it), so no `<t>_legacy_<yyyymm>` table exists anywhere the repository knows. `vector_index.py drop-retired` exists (dry run, `--yes`) but compares nothing with the active generation. |
| R10-03 | Confirmed: Locust harness in `ci/load/` (k6 is not used or installed); `V0_3_0_LOAD_BASELINE.md` and section 4.6 hold no measurement. |
| R10-04 | Confirmed: docs/11 has 136 unchecked and 6 checked items; SAML signatures are verified in `domains/sso/services/saml_signature.py` (344 lines). |
| R10-05 | **Changed.** `GET /status` (`interfaces/http/public_status.py`) derives component state from incidents only; no probe feeds it. No support or incident process document; `runbooks/RESTORE_DRILL_LOG.md` is empty. |
| R10-06 | Confirmed: `16_CHUNKING_OBSERVABILITY` and `16_CONNECTOR_PLATFORM`, `23_MULTILINGUAL_DOCUMENTATION_HELP_ROLLOUT` and `23_TRUST_PANEL_OBSERVABILITY`; links to them in seven files; no link checker. No `0.x` was deployed, so the upgrade guide is cumulative from `0.1.0`. |
| 0.9.0 limits | **Confirmed in code:** `sso_initiate` has no limiter and writes a `saml_request` token per call; JIT users get the model default `provisioned_by="manual"` (`'sso'` is already allowed by `ck_users_provisioned_by`); `session_satisfies_mfa` exempts any `auth_method == "sso"` session in whatever organisation it now serves, and the session row stores no SSO organisation; `list_due_for_reconcile` orders by `last_synced_at`, which failures never move (`BATCH_LIMIT = 200`); `billing_webhook_events` has no purge; `MfaSecretError` escapes as 500; 23 `label-content-name-mismatch` allowlist entries on seven pages; the usage-adoption page does not chart `account_funnel`. SCIM 409: B1 confirms with a test first. |
| Deploy | **Confirmed:** `check_deploy_env.sh` checks images, Redis and pooler only; the chart reads the backend Secret through `envFrom` and cannot see its keys at render time. |
| Migrations | Head `20261129_0003`. B1 adds `20261130_0001` (down `20261129_0003`) and `20261130_0002` (down `20261130_0001`). No other package adds one; a package that needs one stops and reports. |

## 4. Sequence

| Chain | Order | Task | Items | Model | Review |
|---|---|---|---|---|---|
| S | 1 | S1 | R10-01 contract snapshot and breaking-change check; shared anchors and skeleton docs | opus | api |
| A | 1 | A1 | R10-02 behaviour removals and kept deprecations | opus | api |
| A | 2 | A2 | R10-01 contract review: aliases, list shapes, collection scopes, route index | opus | api |
| A | 3 | A3 | R10-06 documentation pass and upgrade guide | sonnet | data |
| B | 1 | B1 | `0.9.0` known limitations (backend), two migrations | opus | api |
| B | 2 | B2 | R10-04 part 1: `signxml`; authentication, MFA, SSO, SCIM, payments, secrets | opus | api |
| C | 1 | C1 | R10-04 part 2: tenant isolation, uploads, prompt injection, MCP and agents, egress | opus | api |
| D | 1 | D1 | R10-02 data-removal tools; R10-03 load, soak, failure-injection scenarios | opus | data |
| D | 2 | D2 | R10-05 readiness, process, status probes; deploy MFA-key check; frontend limits | sonnet | data |

S1 runs first and alone; A, B, C, and D start after S1 is merged. Model reasons: S1 is the
gate every later package must keep green (a false negative lets a breaking change through);
A1 removes behaviour clients could still use; A2 decides the frozen contract and adds
credential scopes (authorisation); B1 MFA exemption, SSO rate limits, SCIM, migrations; B2 and
C1 are the security review (authentication, tenant isolation, SSRF, prompt injection, agent and
MCP policy, secrets); D1 drops irreversible data. A3 and D2 are documentation, templates, a
shell check, a gated probe task, and labelled UI fixes against a precise brief.

## 5. Shared files and contracts

### 5.1 Owners and anchors

Every task re-reads a shared file before editing, edits only its anchor with `Edit`, never
rewrites or reformats a shared file, and re-reads after a failed `Edit`. Anchors use `v100-`.

| File | Task: anchor |
|---|---|
| `backend/alembic/versions/`, `backend/app/models/*` | B1 only. |
| `backend/pyproject.toml`, `backend/uv.lock` | B2 only (`signxml`, exact pin). |
| `frontend/package.json`, `package-lock.json` | Nobody. |
| `backend/app/core/settings/features.py` | A1 removes `chat_ws_allow_query_token`, `chat_pipeline_v2` and updates the deprecation comments to "removal 1.1.0". |
| `backend/app/core/settings/account_security.py`, `billing.py` | B1 under `# v100-B1` (S1 adds the comment lines); B2 under `# v100-B2` in `account_security.py`. |
| `backend/app/core/settings/observability.py` | D2 at the end of `ObservabilitySettings` (`# v100-D2`). |
| `backend/app/core/settings/snapshot.py` | S1 adds `"general_availability"` with `# anchor: v100-B1`, `v100-D2`; booleans and sanitised values only. |
| `backend/tests/fixtures/settings_fields.txt` | A1 removes two lines; B1, D2 add theirs in sorted position. |
| `backend/app/workers/celery_app.py` | S1 adds `# anchor: v100-B1` and `v100-D2` in `INCLUDE`, `TASK_ROUTES`, `BEAT_SCHEDULE`. |
| `backend/app/api/openapi_public.py` | A1 `ERROR_ENVELOPE_SCHEMA` (`detail` deprecated); A2 the scopes sentence of the description. |
| `backend/app/api/openapi_surface.py` | A2 only. |
| `backend/app/core/deprecation.py` | A2 only (parameter alias helper); A1 edits only the scaffold comment. |
| `backend/app/interfaces/http/auth_sso.py` | B1 (`sso_initiate`, `_resolve_user`), then B2. |
| `frontend/openapi.json`, `src/lib/api/generated/schema.d.ts`, `docs/api/openapi.public.json`, `sdk/typescript/src/schema.d.ts` | Every task that changes the API regenerates: `cd frontend && npm run api:update-schema`, `cd backend && .venv/bin/python scripts/export_openapi.py --public ../docs/api/openapi.public.json`, `node frontend/scripts/generate-sdk-types.mjs`. Never hand-merge: take `develop`'s copy and regenerate. |
| `docs/api/contract/openapi.public.v1.json` | S1 creates; only the release integrator rewrites it (`--write-baseline`). |
| `frontend/src/i18n/messages/{en,de,es,fr,ar,fa}.json` | A2 `adminApiKeys`; D2 `adminUsageAdoption`, `appShell`, `workspaceSwitcher` and the namespaces of the seven allowlisted pages. Every key in all six files. |
| `.env.example` (root) | S1 adds `# --- General availability (1.0.0) ---` with `# anchor: v100-A1`, `v100-B1`, `v100-B2`, `v100-D2`; A1 also rewrites the `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` lines. |
| `.github/workflows/openapi-contract.yml` | S1 adds job `api-compat`; A2 adds one step "Check route index" at the end of job `openapi-contract`. A3 adds a docs-links step to `ci.yml` job `validate` (end). |
| `docs/07_API_DESIGN.md` | A1 the handshake list in `## Chat` and the `detail` paragraph in `## Error format`; A2 `## API contract review (1.0.0)` before `## Versioning and deprecation` and edits in `## Collections` text, `## Pagination`; B1 one line each in `## Authentication` (SSO initiate, MFA 503) and `## Billing and payments`; D2 a paragraph at the end of `## Health`; A3 only "planned" wording outside those anchors. |
| `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md` | A1 owns three bullets (`CHAT_WS_ALLOW_QUERY_TOKEN` in `## Authentication`, the legacy session read bullet, the `detail` bullet in `### API`); B2 checks or defers items in `## Reporting safety`, `## Security goals`, `## Authentication` (all subsections, B1 first appends its bullets to the `0.9.0` MFA and SAML subsections), `## Payments`, `## Secrets`, `## Logging safety`, `## Audit logs`, `## Tracing`, `## Supply chain and release integrity`; C1 `## Authorization`, `## Agent tool security`, `## Realtime events`, `## File upload security`, `## MinIO security`, `## Prompt injection defenses`, `## LLM output validation`, `## Rate limiting`, `## Multilingual rollout safety`, `## Caching of security-sensitive data`, `## Workspace portability`, `## Public contact form`, `## Data deletion`, and `### API`, `### Documents`, `### RAG`, `### Database`, `### Workers`, `### Agent tools`; D2 `## Edge and TLS`, `## Security headers`, `## Backups and restore`, `## Reproducible builds and container hardening`, `### Observability`, `### Deployment`, `## Threat model diagram`. Deferred items end with `(deferred: <owner>, <version>)`. |
| `docs/31_SECURITY_REVIEW_1_0_0.md` | S1 skeleton; B2 and C1 fill their sections and append findings rows under their anchor line in `## Findings`. |
| `docs/32_UPGRADE_0_9_TO_1_0.md` | S1 skeleton with `<!-- v100-<task> -->` per task; each task writes its upgrade actions there; A3 writes the cumulative sections. |
| `docs/06_DATABASE_SCHEMA.md`, `docs/27_INGESTION_AND_WORKERS_RUNBOOK.md` | D1 owns "Retention and partitioning" (06) and "Reindex and alias swap" (27); A3 regenerates the rest of 06 and leaves those sections. |
| `docs/12_EVALUATION_AND_MONITORING.md` | One `###` per task (A1, B1, D2) before `## Continuous evaluation`. |
| `docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md` | S1 `## The 1.0 contract` before `## SDK`; A1 `### Removed and kept in 1.0.0` after `### Deprecated routes` and the `detail` sentence; A2 the scopes table, collections note, and deprecated parameters table. |
| `docs/README.md` | S1 lists docs/31 and docs/32; A3 renames and renumbers; D2 adds its roadmap and runbook entries. |
| `docs/CHANGELOG.md` | One line per task under `[Unreleased]` `### Added`, directly after the line starting "- `docs/roadmap/V1_0_0_IMPLEMENTATION_PLAN.md`"; A1 (and A2 if any) also under `### Removed`, which S1 adds after `### Changed` of `[Unreleased]`. |
| `deploy/**`, `infra/**` | D2 only. |
| `docs/16_*`, `docs/23_*` | A3 only (renames); other tasks do not edit them. |

### 5.2 Contracts between chains

1. **Worktrees and checks.** Branch `feat/v1.0.0-<task>` in `../rudix-v100-<task>` from the
   current `develop`. Backend changes run `make install`, `make lint`, `make test`, and
   `make test-postgres` on `rudix_test_<task>` at `127.0.0.1:55432` (if `rudix-test-pg` is not
   running, report it; never start it). Frontend changes run `npm ci` once, `format:write`,
   `typecheck`, `lint`, `test:coverage`, `build`, `api:check`, `check-bundle-budgets.mjs`, and
   Playwright when routes, layouts, runtime configuration, auth, or public pages change.
   Chart or compose changes run `deploy/scripts/check_helm_chart.sh` and
   `check_compose_config.sh`. Restore `frontend/AGENTS.md` and `frontend/tsconfig.json` with
   `git checkout --` before committing. No container is started, stopped, or created; no
   provider is called over the network.
2. **Contract gate (S1).** Every package that touches the HTTP surface runs
   `cd backend && .venv/bin/python scripts/check_api_compat.py` and keeps it green. A breaking
   finding is never waived in a package; it is redesigned additively.
3. **Removal proof (A1).** Each removal has a test that the old path now fails in the
   documented way, a `### Removed` changelog line naming the replacement, and the `git grep`
   commands and their empty results recorded in the commit message.
4. **Security fixes (B2, C1).** A fix that needs a migration, a dependency, or a file owned by
   another chain that has not merged yet stops and is reported; the finding stays open and
   the readiness checklist shows the release as blocked. Open findings carry area, severity,
   owner, and target version only.
5. **No measured figures.** D1 and D2 write templates and "operator: not yet done"; tests
   check that the templates hold no numbers in result cells.

## 6. Work packages (summary; the task briefs hold the detail)

- **S1:** snapshot, `contract_compat.py` (paths, operations, operation ids, parameters,
  required-ness, request and response properties, types, formats, enums, nullability, success
  statuses, media types, security), CLI with `--current`, `--format`, `--write-baseline`,
  tests per rule, live-export test, CI job, docs/29 and docs/14, anchors, skeleton docs.
- **A1:** `?token=` and `CHAT_PIPELINE_V2` removed with startup warnings for set values;
  removal tests; scaffolds kept (unused frontend clients removed); `detail` kept and marked;
  deprecation notes with removal versions across settings, `.env.example`, docs/03, docs/11,
  docs/29, READMEs; decision table in docs/29.
- **A2:** public route review table; `search` as canonical search parameter for documents and
  collections (old names deprecated aliases with headers); `limit` and `offset` on collection
  list responses; `collections:read` and `collections:write` scopes; generated route index
  `docs/api/ROUTE_INDEX.md` with `--check`; docs/07 coverage test for public operations.
- **A3:** renames with stubs, link checker test and CI step, "planned" pass, generated table
  section of docs/06, rewritten 04 and 05, cumulative upgrade guide, SECURITY.md versions.
- **B1:** SSO initiate limits; SCIM 409; MFA key mismatch 503; SSO exemption per
  organisation (`20261130_0001`); reconcile attempts and event retention (`20261130_0002`);
  JIT `provisioned_by="sso"`.
- **B2:** `signxml` swap with wrapping, unsigned, and partially signed tests; review of
  authentication, MFA, step-up, recovery, SSO, SCIM, payment webhooks, secrets; fixes.
- **C1:** review of strict RLS and isolation, uploads, prompt injection, MCP and agent tool
  policy, webhook and connector egress; fixes.
- **D1:** `drop-legacy`, comparisons in `drop-retired`, runbooks; target, soak and
  failure-injection profiles, results template next to the `R03-09` baseline.
- **D2:** release-readiness checklist, support and incident process, runbook command check,
  status probes, deploy MFA-key check, usage-adoption funnel chart, accessibility fixes,
  `bump_version.py` targets.

## 7. Verification for the release

```bash
cd backend && make install && make lint && make test && make test-cov
cd backend && TEST_DATABASE_URL=postgresql+asyncpg://rudix:rudix@127.0.0.1:55432/rudix_test make test-postgres
cd backend && make check-revisions && .venv/bin/python scripts/check_migration_safety.py --all
cd backend && .venv/bin/python scripts/export_openapi.py --check ../frontend/openapi.json
cd backend && .venv/bin/python scripts/export_openapi.py --public --check ../docs/api/openapi.public.json
cd backend && .venv/bin/python scripts/check_api_compat.py && .venv/bin/python scripts/export_route_index.py --check
cd backend && .venv/bin/pytest -m "isolation or guardrails or accuracy_smoke"
deploy/scripts/check_helm_chart.sh && deploy/scripts/check_compose_config.sh
deploy/scripts/check_observability_config.sh
cd frontend && npm ci && npm run format && npm run lint && npm run typecheck && npm run test:coverage
cd frontend && npm run build && node scripts/check-prerendered-routes.mjs && npm run api:check
cd frontend && node scripts/check-bundle-budgets.mjs && PLAYWRIGHT_USE_BUNDLED_BROWSER=true npx playwright test
```

Coverage stays at or above the ratchets (backend 83.8; frontend statements 70.6, branches
62.6, functions 64.4, lines 71.5). `alembic heads` reports `20261130_0002`; `downgrade
20261129_0003` and `upgrade head` pass on a scratch PostgreSQL database. All 144 static routes
prerender, parity tests pass, no bundle budget is raised, `e2e/a11y-allowlist.json` is empty.

## 8. Operator steps (not done in the repository)

1. Push `develop`, run every workflow on GitHub, and make "API breaking-change check" (and
   the checks listed in docs/14) required in branch protection on `main`.
2. External penetration test against staging; feed findings into docs/31 (private channel per
   `docs/SECURITY.md` for anything unfixed); no tag with an open critical or high finding.
3. Build the images (CI `release.yml`) and confirm `signxml` installs from `uv.lock`.
4. Load at target scale on the production topology with the graduated defaults, a soak of at
   least 24 hours, and the failure-injection run (`ci/load`, D1 profiles); fill
   `V1_0_0_PERFORMANCE_SIGNOFF.md`; approve any exception in writing.
5. Restore drill and failover drill within the quarter (`runbooks/RESTORE_DRILL_LOG.md`);
   on-call rota and escalation; review every runbook; enable `STATUS_PAGE_PROBES_ENABLED`.
6. Staging for one week with no SLO breach; flip only the defaults whose gates passed.
7. Data removal, only after the checks pass: `partition_table.py drop-legacy` for each
   converted table and `vector_index.py drop-retired --yes` (both dry runs first).
8. Set `AUTH_MFA_ENCRYPTION_KEY` (or the connector key) in every staging and production
   Secret before deploying; re-import IdP certificates where `sso_certificate_missing`.
9. Tag `v1.0.0` on `main` (the version strings were set on `develop` on 2026-11-29; `scripts/bump_version.py --check` must pass with the tag).

## 9. Exit criteria that stay operator-only

- "The breaking-change check is a required status check" (`R10-01`): the job exists and runs
  in `make test`; requiring it is step 1.
- `R10-03` targets met or excepted; `R10-04` external test; `R10-05` rota, drills, live
  probes; one week on staging; every CI gate green on GitHub.

Checked here instead: the contract check, removals and their failure tests, the internal
review with fixes, the PostgreSQL lane, migration round trip, tooling dry runs against
PostgreSQL and fakes, chart and compose rendering, Playwright with mocked APIs.

## 10. Deferred

- Removal of the scaffold routes (after 2027-03-01, `1.1.0`), the legacy session read, the
  seven `0.9.0` flags, `SSO_CALLBACK_TOKEN_IN_URL`, and the legacy Sentry client (`1.1.0`);
  the `detail` alias and deprecated parameter aliases (`/api/v2`).
- Default flips that wait for staging evidence (section 2); post-1.0 candidates in the spec.
- Backfill of `provisioned_by` for JIT users created before `1.0.0` (no reliable marker).
- Items still deferred from `0.9.0` section 10 and `0.8.0` section 10.

## 11. Change Notes

- 2026-11-28: Initial version, written after checking the `1.0.0` spec against the code at
  `e3b6090f`, with the owner's instruction to take the recommended option on each open
  decision.
- 2026-11-29: Status section after the release integration check on `develop` at `4a4ea25f`.

## 12. Status

Release integration check on `develop` at `4a4ea25f` (R10-00). It started at `61ac0dc9` and
was run again after B2 (`c2659e9c`) and then `fix/codeql-alerts` (`4a4ea25f`, SAML
certificate parsing, browser-storage allowlists, test hostname checks) were merged during
the check. Only what is stated here was run or read.

**Merged (all nine packages):** S1, A1, A2, A3, B1, B2, C1, D1, D2, each a fast-forward of
`develop` (its reflog). B1's package review failed: the reviewer's SSO-fallback fix was
not committed, and the B1 worktree was left dirty. B1 then landed at 22:47 from
`feat/v1.0.0-b1-fix` (tip `7676c073`). That branch adds `f9def566`, the same change as the
reviewer's patch (SSO rows without an SSO organisation fall back to their own
organisation), and `cacb74fe` (backfill outside the `ADD COLUMN` lock, billing beat tasks
under RLS). The release integrator read both. The fallback's premise holds: the 0.9.0 and
1.0.0 SSO callbacks open the session in the configuration's organisation, refresh rotation
copies `sso_organization_id`, and a search of `app/` found no assignment to a session row's
`organization_id` after creation (the active organisation is chosen per request). B2's
`sso_session_scope.py` applies the same fallback. B2 landed at 23:44 (`c2659e9c`). No package
is deferred or left unmerged.

**Checks on `develop` at `4a4ea25f` plus this branch (all passed):**

- Backend: `make lint` (ruff; mypy on 1069 files). `make test` 8056 passed, 554 skipped.
  `make test-cov` 84.23% (no `.env`, as in CI).
- PostgreSQL: `make test-postgres` 504 passed, 15 skipped. Each skip needs `TEST_REDIS_URL`
  or `TEST_MIGRATIONS_DATABASE_URL`, or covers an SQLite-only fallback. With
  `TEST_MIGRATIONS_DATABASE_URL` set, `test_migrations_1_0_0_pg.py`,
  `test_migrations_0_9_0_pg.py` and `test_rls_enforcement_pg.py` 27 passed.
- Migrations: `alembic heads` is `20261130_0002` (one head). `downgrade 20261129_0003` and
  `upgrade head` passed on a scratch PostgreSQL database. `check_migration_safety.py --all`
  OK (108 files).
- API contract: OpenAPI `--check` (full and public), SDK types, the route index, and
  `check_api_compat.py` passed.
- Deploy: Helm, compose, and observability config checks passed.
- Frontend: `typecheck`; `lint` (0 errors, 2 existing warnings); `format`; `test:coverage`
  3139 tests in 310 files; `build`; all 144 static routes prerendered; all 112 routes within
  budget; `api:check`; Playwright 448 passed; `e2e/a11y-allowlist.json` empty.

**`make audit`:** pip-audit reports 13 advisories, all in `virtualenv` 21.14.5 (dev-only,
through `pre-commit`), so the strict target exits 1. The CI gate
(`ci/scripts/security_severity_gate.py`) allowlists all 13 with a reason (the fixed release
needs `packaging>=26.3`, which `langfuse<3` blocks), valid until 2027-02-28, and reports 0
actionable findings. `signxml` 5.3.0 has no finding.

**Security review:** docs/31 has 31 findings (B2-01 to B2-15, C1-01 to C1-16) and none is an
open critical or high. The critical B2-13 and the highs B2-01 and C1-01 to C1-03 are fixed.
The 17 open rows are medium, low, or info, each with an owner and `1.1.0`. In docs/11, 85
items are checked and 83 unchecked; 72 of the unchecked have an owner or deferral and 11 do
not (`### API`, `### Database`, `### Workers`; listed in the readiness checklist).

**Integration fixes on this branch:**

- Coverage ratchets raised to the measured values: backend `fail_under` 84.2; frontend
  statements 70.8, branches 62.8, functions 64.6, lines 71.7 (measured 70.85, 62.81, 64.61,
  71.75).
- The 1.0 contract re-snapshotted with `--write-baseline`. It equals
  `docs/api/openapi.public.json` with all nine packages, so A2's `search`, `limit` and
  `offset` are frozen.
- Release-readiness rows updated for the re-snapshot, the A3 link and schema-document
  checks, and `R10-04`.
- Checked and found nothing to fix: no setting or metric is defined twice (657 settings
  fields, 126 metric names); the CHANGELOG has one line per package and no duplicate lines;
  docs/README lists every document (`16_` and `23_` are moved stubs).

**Still to verify on staging or by the operator:**

- Everything in sections 8 and 9.
- The live-Redis tests (`TEST_REDIS_URL`; no Redis was available here).
- A rolling deploy from 0.9.0 with live SSO sessions (the B1 fallback).
- Migrations `20261130_0001` and `20261130_0002` on production-sized
  `auth_refresh_sessions` and `billing_webhook_events`.
- `signxml` installing in the built images.
- That existing API keys which list collections get the `collections:read` scope: A2 now
  answers 403 without it.
- That foreign-identity SSO sessions behave as intended: `SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS`
  defaults to `true` (B2), and `false` keeps 0.9.0.
- `SEARCH_ALIASES_DEPRECATED_SINCE` (2026-11-28, the development date) against the real
  release date.
