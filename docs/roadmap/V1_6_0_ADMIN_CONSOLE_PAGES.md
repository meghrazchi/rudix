# V1.6.0 admin console and settings pages

**Status: ACCEPTED as page specification.** Where it differs from [APP_UI_REDESIGN_PLAN.md](APP_UI_REDESIGN_PLAN.md), the plan wins. Page-by-page specification of the admin console, including all
organization settings. The navigation, shell, rules and user pages are in
[V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md](V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md); read that first.
Every page here exists today unless marked **(new)**; "Today" names the current route or
component so the build keeps every existing capability.

Each page lists: **Who** can open it, its **purpose** (shown under the title), its
**content**, its **actions**, and what **changes** from today. All pages also need the five
states from the main brief (loading, empty, error, forbidden, rate limited).

Base route: `/admin/<group>/<page>`; old routes redirect for one release.

## Page templates

- **Overview template**: numbers row, "needs attention" list, shortcuts.
- **Table template**: title + purpose, primary action button, search, filter chips, table,
  detail drawer on row click, bulk action bar.
- **Form template**: sections with a heading and helper text on the left, fields on the
  right; sticky save bar with "unsaved changes"; history link ("Changed by … on …").
- **Detail template**: header with status and actions, tabs for sub-areas.

## 0. Overview

### Admin home `/admin`
- **Who**: anyone who can open at least one admin page; content filtered by permission.
- **Purpose**: "What needs your attention, and how your workspace is doing."
- **Content**:
  - Setup progress (the checklist from the main brief, section 7) until complete.
  - Needs attention: failed jobs, connectors needing re-authorisation or failing, invalid
    model keys, pending agent approvals, open feedback items of high severity, plan limits
    above 80%, open incidents, SSO certificate expiring.
  - Numbers: active members (7 days), questions (7 days), ready files, connected sources,
    estimated cost this month.
  - Shortcuts: Invite people, Connect a source, Models and keys, Audit log.
- **Changes**: replaces the 32-card landing page (F9, F10); every card text is specific.

## 1. People

### Members and invitations `/admin/people/members`
- **Today**: `/admin/team` (AdminTeamPage).
- **Who**: `team:view` (read), `team:manage` (change); security admin read only.
- **Content**: tabs **Members** (name, email, role, status, last active, provisioned by:
  manual, SSO, SCIM) and **Invitations** (email, role, sent, expires, status). Seat usage bar
  from the plan.
- **Actions**: Invite (emails, role, optional message), change role, deactivate, reactivate,
  remove, reset MFA, set temporary password (where allowed), resend or revoke invitation,
  promote to owner (owners only; at least one owner remains) **(new)**.

### Roles and permissions `/admin/people/roles`
- **Today**: `/admin/roles` and `/admin/permissions` (two pages, F4).
- **Who**: `roles:view`, `roles:manage`.
- **Content**: tabs **Roles** (built-in roles with plain descriptions, custom roles),
  **Permission matrix** (roles × permissions, read-only for built-in), **Resource access**
  (grants and denies on documents, collections, connectors), **Conflicts**.
- **Actions**: create, edit, delete custom role (name, description, base role, permissions);
  add or remove grant or deny; resolve conflict.

### Access checker `/admin/people/access`
- **Today**: `/admin/access-debugger` and `/admin/permissions-access` (report).
- **Who**: `security_center:view`.
- **Content**: tab **Check access**: pick a person and a resource (document, collection,
  connector, chat feature); result "Can / Cannot" with the reason chain in plain words. Tab
  **Access report**: who can reach what, filters, export.
- **Changes**: one page for "who can do what" questions.

### Single sign-on and provisioning `/admin/people/sso`
- **Today**: `/admin/sso`, `/admin/scim`, domain verification inside SCIM.
- **Who**: owner, admin, security admin (read).
- **Content**, three steps on one page:
  1. **Domains**: add domain, DNS TXT record to copy, verify, status. A verified domain is
     the basis for SSO **(rule from the tenancy document)**.
  2. **Single sign-on (SAML)**: service provider entity ID and ACS URL to copy; identity
     provider metadata URL or XML, SSO URL, entity ID, signing certificate (status and
     expiry), SSO domain (choose from verified domains), enforce SSO toggle (link to
     Security policy), change note, test sign-in, remove.
  3. **User provisioning (SCIM)**: base URL, token (last four characters, rotate, disable),
     provisioned and deprovisioned counts, last event.

## 2. Sources

### Connectors `/admin/sources/connectors`
- **Today**: `/connectors`, `/connectors/new/[provider]`, `/connectors/[id]`
  (`/settings/connectors` duplicate, F1).
- **Who**: owner, admin.
- **Content**:
  - Numbers: connected sources, syncing now, failed, need re-authorisation.
  - Connections table: source, status in words, last sync, items indexed, next sync.
  - Catalogue: Google Drive, Confluence, Microsoft SharePoint / OneDrive, Notion, with one
    line each and "Connect" / "Add another".
  - Banner: "Connectors are optional; you can also upload files."
- **Setup** (side panel wizard, four steps): Basics (name, account), Scope (folders, drives,
  spaces, pages, databases, depth, attachments, comments), Permissions (requested scopes with
  risk notes, read-only sync, retention, who can see synced items, confirm), Review → sign in
  with the provider.
- **Connection page** (detail template), tabs:
  - **Overview**: status, items, last and next sync, current sync progress, **Test in chat**,
    Sync now, Pause or resume.
  - **Sync history**: runs (status, trigger, seen, added or updated, deleted, duration),
    live log (download).
  - **Problems**: recent errors, retry, force full resync.
  - **Changes to review**: permission review before first sync; conflicts (access changed,
    renamed, moved, access revoked) with resolve or dismiss.
  - **Settings**: schedule (every N minutes or manual), scope, credentials (status, scopes,
    expiry, Reconnect), Disconnect.
- **Changes**: tabs instead of one long page; Test in chat added.

### Upload and processing `/admin/sources/processing`
- **Today**: Settings › Organization (ingestion defaults, chunking profiles),
  `/admin/failed-jobs`, `/admin/documents/deletion`.
- **Who**: owner, admin.
- **Content**, tabs:
  - **Upload rules**: allowed file types, maximum size, maximum pages, index automatically,
    duplicates (allow, replace, skip), reprocessing policy, default tags.
  - **Chunking profiles**: list, create or edit (name, strategy, size, overlap, minimum
    tokens, language), preview on a sample file.
  - **Failed jobs**: table (type, item, attempts, error in words, retryable), detail drawer,
    retry, bulk retry.
  - **Deletions**: requested, in progress, retained by policy, failed; retry.

### Metadata fields `/admin/sources/metadata`
- **Today**: `/admin/taxonomy`.
- **Content**: fields (key, label, description, allowed values, order); create, edit,
  delete; where each field is used.

### Source health `/admin/sources/health`
- **Today**: `/admin/source-health`, `/admin/freshness-thresholds`.
- **Content**: tab **Health**: totals (ready, failed, pending, scanned text needed, low scan
  quality, table warnings, outdated, deprecated, expired, unreviewed), charts (status mix,
  failures over 30 days, outdated by collection, scan quality, reviews by owner, connector
  freshness), files missing metadata, assign reviewer. Tab **Freshness rules**: thresholds per
  collection or type.

### Verified answers `/admin/sources/verified-answers`
- **Today**: `/admin/verified-answers` (tabs exist).
- **Content**: tabs Needs review, All, Expiring, Deprecated; review, approve, edit,
  deprecate, restore, version history.

### Organization memory `/admin/sources/memory`
- **Today**: `/admin/memory` ("Org Memory", F8).
- **Content**: saved workflows and instructions the assistant may reuse: table (name, type,
  roles, status, steps, uses), search and filters, create, edit, disable.

## 3. AI and answers

### Models and keys `/admin/ai/models`
- **Today**: `/admin/model-provider`, `/admin/model-keys`, `/admin/model-diagnostics`, the
  unmounted model profiles screen (F19, F20).
- **Who**: owner, admin (model keys: `model_credentials:view` / `:manage`).
- **Content**, tabs:
  - **Models**: active provider, answer model, embedding model, fallback model, disabled
    models, limits (max tokens, timeout, retries), change note, reset, change history.
  - **Keys**: per provider (OpenAI, Anthropic, Gemini): status, last four characters, set,
    replace, remove (password confirmation); "Use only our own keys"; embedding provider and
    model. Shown only when the operator enabled organization keys.
  - **Profiles** (mount `AdminModelProfilesPage`): task-based profiles and precedence.
  - **Diagnostics**: capabilities per model (streaming, tools, JSON, embeddings), context
    window, task assignments, provider health, **Test connection**.

### Answer settings `/admin/ai/answers`
- **Today**: unmounted `RagProfilesSection` and `AdminAIResponsePolicyPage` (F20), prompt
  templates in Settings › Organization.
- **Content**, tabs:
  - **Retrieval profiles**: profiles with versions, rollback, collection overrides.
  - **Response policy**: per organization and collection (what the assistant may and may not
    answer, refusal wording), with audit.
  - **Prompt templates**: template, variables, versions, change note.

### Agents and tools `/admin/ai/agents`
- **Today**: `/admin/agent-policy`, `/admin/chat-tools`, `/admin/governance`, `/admin/mcp`.
- **Content**, tabs:
  - **Budgets**: maximum steps, tool calls per run, tokens, cost; per-tool overrides;
    effective policy.
  - **Chat tools**: tool, status, required roles and permission, feature flag.
  - **Approvals**: approval queue and policy (who approves what).
  - **External tools (MCP)**: server status, exposure and trust controls, access, rate
    limits, available tools, recent audit events, setup instructions, external servers.

### Slack and Teams `/admin/ai/bots`
- **Today**: `/admin/bots`.
- **Content**: installations, channel mapping (channel → sources), people, usage, settings,
  disconnect.

## 4. Insights

### Usage and cost `/admin/insights/usage`
- **Today**: `/admin/usage`. **Who**: owner, admin, billing admin.
- **Content**: date range, trend, by feature area, top users and models by cost, by provider
  and key source, cost and tokens per stage, export. Link to Plan and billing.

### Adoption `/admin/insights/adoption`
- **Today**: `/admin/usage-adoption`.
- **Content**: active, new and returning people; questions, uploads, connectors, citation
  clicks, saved answers, invitations; activation funnel with biggest drop-offs; adoption by
  role; feature use.

### Answer quality `/admin/insights/quality`
- **Today**: `/admin/trust-analytics`, `/admin/query-analytics`.
- **Content**: tab **Trust**: answers, not-found rate, average confidence, citation support,
  conflict rate, unsupported claims removed, distribution and daily trend. Tab **Knowledge
  gaps**: unanswered or low-confidence questions grouped by type, status (open, in review,
  resolved, dismissed), assign and resolve.

### Feedback review `/admin/insights/feedback`
- **Today**: `/admin/feedback-review`. **Who**: owner, admin, reviewer (reviewers: no export,
  metrics or redact).
- **Content**: summary (open, high severity, resolved), filters (rating, reason, severity,
  status, category, model, document, confidence), queue, detail panel, convert to evaluation
  case, export.

### Safety tests `/admin/insights/safety`
- **Today**: `/admin/safety-evals`. **Content**: latest run, results, history, run now.

### Knowledge graph health `/admin/insights/graph`
- **Today**: `/admin/graph-observability`. Shown when the graph feature is on.

## 5. Security

### Security overview `/admin/security`
- **Today**: `/admin/security-center`. **Who**: owner, admin, security admin.
- **Content**: posture score in words, recommendations with one-click links to the setting,
  controls by category (identity, policy, infrastructure, integrations, AI safety). Links to
  settings, never duplicates them (F18).

### Security policy `/admin/security/policy`
- **Today**: Settings › Security tab.
- **Content** (form template):
  - **Sign-in**: enforce SSO, require MFA (all, admins only), session timeout, invite only,
    allowed email domains.
  - **Rate limits**: chat, upload, delete, agent, evaluation, API key.
  - **AI safeguards**: prompt-injection protection, citation validation, output validation,
    tool policy (shown with their current state; read-only where the platform fixes them).
- Personal MFA and sessions move to the user's profile.

### Audit log `/admin/security/audit-log`
- **Today**: `/admin/audit-logs` (`/admin/audit` duplicate, F1).
- **Content**: summary (events, people, security alerts), filters (person, action, result,
  severity, dates, IP, request, resource), table, event drawer, export CSV or JSON.

### Data export and deletion `/admin/security/data`
- **Today**: `/admin/portability`, retention settings, Danger zone.
- **Content**: request export (sections), validate and import (supported sections), job
  status and download, retention defaults, **Request organization deletion** (owner only;
  creates a deletion request handled by the platform operator, tenancy document section 6).

## 6. Developers

### API keys `/admin/developers/api-keys`
- **Today**: `/admin/api-keys`. **Who**: owner, admin, developer.
- **Content**: active and revoked keys (name, scopes, created by, last used, expiry); create
  (name, description, scopes, expiry), shown once; rotate; revoke. Scopes the creator does
  not hold are not offered.

### Service accounts `/admin/developers/service-accounts`
- **Today**: `/admin/service-accounts` (no link today, F10).
- **Content**: accounts (name, environment, scopes, status), create, issue token (shown
  once), revoke token, deactivate.

### Webhooks `/admin/developers/webhooks`
- **Today**: `/admin/webhooks` (no link today, F10).
- **Content**: endpoints (name, URL, events, status), create, signing secret (shown once),
  delivery log with retry, disable, delete, send test.

## 7. Organization (settings)

### Organization profile `/admin/organization`
- **Today**: Settings › Organization (profile part).
- **Content**: name, logo, slug (read only), organization ID (copy), primary domain (from
  verified domains), support email, created date, plan (read only, link). Owner-only
  section **Owners**: list of owners, promote, step down.

### Workspace defaults `/admin/organization/defaults`
- **Today**: Settings › Organization (workspace defaults).
- **Content**: default member role, default file visibility, default collection, retention
  policy, who may download originals, who may use agents, evaluations and external tools,
  landing page default for new members (Chat).

### Plan and billing `/admin/organization/billing`
- **Today**: Settings › Billing tab. **Who**: owner, billing admin.
- **Content**: current plan and cycle, seats, storage and question allowance with usage bars,
  manage payment (provider portal when configured), billing contact, invoices, plan change
  request (goes to the provider when plans are managed by the platform operator).

### Quotas and limits `/admin/organization/limits`
- **Today**: `/admin/quotas`.
- **Content**: each limit (seats, uploads, questions, tokens, storage, evaluations, API calls,
  connectors, agent runs) with plan value, current use and organization value; change
  history. Organization admins may **lower** limits; raising above the plan is a platform
  operator action (tenancy document section 5).

### Email `/admin/organization/email`
- **Today**: `/admin/email`.
- **Content**: delivery status, last 24 hours, delivery log, send test, preview templates.

### Feature flags `/admin/organization/features`
- **Today**: `/admin/feature-flags` (28 flags).
- **Content**: grouped by area (Answers, Sources, Agents and tools, Knowledge graph,
  Experimental) with plain names and one line each, state, source (platform default or
  organization), reason required to change, reset to default. Operator-only flags are shown
  read-only with "Managed by your provider".

## 8. System

### Health and status `/admin/system/health`
- **Today**: `/admin/observability`, `/admin/monitoring`, `/admin/system-health` (F5).
- **Content**, tabs: **Overview** (services up or down, API errors and latency, answer
  latency, indexing backlog, storage), **Models** (provider health), **Indexing**,
  **Storage**. Links to Incidents.

### Incidents `/admin/system/incidents`
- **Today**: `/admin/status`.
- **Content**: overall status, active and resolved incidents, create incident (status,
  severity, public banner, affected services, notes), timeline.

### Search index `/admin/system/search-index`
- **Today**: `/admin/vector-index` ("Vector Index", F8).
- **Content**: active embedding model, dimensions, generation, active since, rebuild
  progress, start a new embedding model (with confirmation and cost note).

### Troubleshooting bundle `/admin/system/troubleshooting`
- **Today**: `/admin/troubleshooting-bundle`.
- **Content**: choose sources (logs, configuration, jobs), redaction settings, generate,
  download.

## Not in navigation

- `/admin/error-probe`: development builds only.
- `/admin/onboarding`: its options (sample documents, checklist reset) move into Admin home
  (setup progress) and Workspace defaults.
- `/settings`: redirects (admins → Organization profile, others → profile).

## Platform console (separate, not part of the organization admin console)

Creating, suspending and deleting organizations is done by the platform operator in a
separate console (`/platform`), specified in
`38_MULTI_TENANT_ORGANIZATION_PROVISIONING.md` (branch `docs/redesign-briefs`).
Pages to design there: Organizations list (name, slug, state, plan, members, created),
Create organization (form from section 4.3 of that document), Organization detail (state,
plan, usage totals, owners, audit of platform actions; Suspend, Resume, Change plan, Request
deletion), Operators, Platform audit log. It must look clearly different from the
organization admin console (for example a distinct header colour and "Platform" label) so
nobody confuses the two.
