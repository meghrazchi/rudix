# V1.6.0 information architecture (proposal)

Work package R16-02. **Status: PROPOSAL. Nothing here is implemented and no route,
component or style has changed.** The owner accepts or changes this document before any
design is applied (R16-03 onward). Every page named below exists today; the findings
(F1 to F20) and role task lists are in [V1_6_0_UI_FINDINGS.md](V1_6_0_UI_FINDINGS.md) and
the route data is in [V1_6_0_UI_INVENTORY.md](V1_6_0_UI_INVENTORY.md).

## 1. Principles

1. Navigation follows tasks, not internal features.
2. Two areas: the **user area** (everyone) and the **admin area** (owner, admin, and the
   narrow roles below), each with a small fixed set of groups.
3. One home for each setting. Personal settings sit under the profile menu, organization
   settings under the admin area; no setting appears in both (fixes F6, F18).
4. Access is decided in one place per page (route role plus permission), and a page never
   shows a navigation entry the user cannot open (fixes F2, F3, F14).
5. A moved page leaves a redirect for one release.

## 2. User area

| Group                                       | Pages (existing routes)                                                                                              | Replaces today                                                    |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| Home                                        | Dashboard `/dashboard`                                                                                               | Dashboard                                                         |
| Ask                                         | Chat `/chat`, Agent workspace `/workspace/agent`                                                                     | Chat, Agent Workspace                                             |
| Library                                     | Documents `/documents`, Collections `/collections`, Saved and verified answers `/knowledge`, Graph explorer `/graph` | Documents, Collections, Graph Explorer, hidden `/knowledge` (F11) |
| Activity                                    | Chat history (inside Chat), shared items (`/chat/shared/*`, `/chat/answer-shared/*`), Reports `/reports`             | Reports, deep links only                                          |
| Quality (reviewer, developer, admin, owner) | Evaluations `/evaluations` incl. A/B tests, Pipeline explorer `/rag-pipeline`                                        | Evaluations, hidden Pipeline Explorer (F12, F13)                  |

Profile menu (every role): Profile and preferences `/user/profile`, Help, Sign out.
The Profile tab of `/settings` goes away (F6). Owners and admins also see "Admin" there.

## 3. Admin area

One landing page with six groups, replacing the five sections and the flat list of 32
cards. Names describe the task (F8). Page names in parentheses are today's names.

Where a screen is not a route today, the list says where it lives now. "(new route)" means
a proposed route over an existing component; it adds no backend endpoint.

**People and access**

- Team (`/admin/team`), Roles (`/admin/roles`)
- Who can access what (`/admin/permissions`, today "Access Management")
- Access debugger (`/admin/access-debugger`), Access report (`/admin/permissions-access`)
- Single sign-on (`/admin/sso`), User provisioning (`/admin/scim`)
- Service accounts (`/admin/service-accounts`), API keys (`/admin/api-keys`), Webhooks
  (`/admin/webhooks`)
- Organization profile (today the Settings Organization tab profile section; new route
  `/admin/organization`)

**Knowledge**

- Connectors (`/connectors`), Metadata fields (`/admin/taxonomy`)
- Chunking profiles and ingestion defaults (today sections of the Settings Organization
  tab; new route `/admin/ingestion`)
- Document trust: Source health (`/admin/source-health`, where trust status is reviewed) and
  Freshness thresholds (`/admin/freshness-thresholds`); the per-document trust control stays
  on the document detail page
- Verified answers (`/admin/verified-answers`)
- Document deletion (`/admin/documents/deletion`), Failed jobs (`/admin/failed-jobs`)
- Vector index (`/admin/vector-index`), Data portability (`/admin/portability`)

**AI and models**

- Model keys (`/admin/model-keys`), Model provider (`/admin/model-provider`)
- Model diagnostics (`/admin/model-diagnostics`); provider health stays a section of the
  Health overview (Operations) and is linked from here
- Model profiles (`AdminModelProfilesPage`, not mounted today, F20; new route
  `/admin/model-profiles`)
- Retrieval profiles (`RagProfilesSection`, not mounted today, F20) and Prompt templates
  (today a Settings Organization section); new route `/admin/retrieval`
- Response policy (`AdminAIResponsePolicyPage`, not mounted today, F20; new route
  `/admin/response-policy`)
- Agent tools and approvals (`/admin/agent-policy`, `/admin/chat-tools`,
  `/admin/governance`)
- External tools (MCP, `/admin/mcp`), Organization memory (`/admin/memory`)
- Chat bots for Slack and Teams (`/admin/bots`)

**Quality**

- Evaluations and quality gates (`/evaluations`), A/B tests (`/evaluations/ab-tests`)
- Safety evaluations (`/admin/safety-evals`), Feedback review (`/admin/feedback-review`)
- Answer trust (`/admin/trust-analytics`), Question analytics (`/admin/query-analytics`)
- Graph health (`/admin/graph-observability`)

**Usage and cost**

- Usage (`/admin/usage`), Adoption (`/admin/usage-adoption`)
- Quotas and limits (`/admin/quotas`)
- Billing (today the Settings Billing tab; new route `/admin/billing`)

**Operations**

- Health overview: `/admin/observability` (includes provider health), `/admin/monitoring`
  and `/admin/system-health` merged into one page with tabs
- Status and incidents (`/admin/status`), Feature flags (`/admin/feature-flags`)
- Audit log (`/admin/audit-logs`), Security centre (`/admin/security-center`), Security
  policy (today the Settings Security tab; new route `/admin/security-policy`)
- Email (`/admin/email`), Troubleshooting bundle (`/admin/troubleshooting-bundle`)
- Onboarding checklist (`/admin/onboarding`)

The plan lists "provider health" and "billing" as pages; in the code they are a section of
Observability and a Settings tab, so they are placed as described above.

Not listed on purpose: `/admin/error-probe` (a test probe; move behind developer mode or
remove) and `/admin/audit` (alias, see section 7).

Organization settings (`/settings` Organization and Security tabs) become pages in People
and access (organization profile, workspace defaults, danger zone), Knowledge (ingestion
defaults, chunking profiles), AI and models (prompt templates) and Operations (security
policy). `/settings` itself stays as a redirect for one release.

### Narrow roles

| Role           | Sees                                                                                                              |
| -------------- | ----------------------------------------------------------------------------------------------------------------- |
| Developer      | User area, plus a "Developer" group in the admin area limited to API keys, Webhooks, Service accounts (fixes F2)  |
| Security admin | Admin area limited to Security centre, Audit log, Team (read) (fixes F3)                                          |
| Billing admin  | Admin area limited to Billing, Usage, Quotas and limits (fixes F3)                                                |
| Reviewer       | Feedback review, shown in Quality (`canViewFeedbackReview` already admits reviewers; the `/admin` guard does not) |

This needs the route guard to accept a permission in place of the owner/admin role list. It
is a navigation and guard change only; backend permissions already exist.

Reviewer access is the exception: there is no feedback-review permission today. The backend
gates `/feedback-review` by role (`_REVIEW_ROLES` in
`backend/app/interfaces/http/feedback_review.py` is owner, admin and reviewer), and the
frontend `canViewFeedbackReview` is a role check too. Proposal: give the
`/admin/feedback-review` route its own `allowedRoles` entry (owner, admin, reviewer) in the
typed navigation definition (R16-04), overriding the owner/admin list of the `/admin` prefix,
rather than adding a new permission.

Reviewers get list, view and triage only. In the same backend file, `/feedback-review/export`,
`/feedback-review/metrics` and `/feedback/{id}/redact` accept `_ADMIN_ROLES` (owner, admin)
only, while the page's `FeedbackSummary` shows the CSV export button to every user today.
R16-04 must hide the export, metrics and redact actions for reviewers, so a reviewer never
sees an action that returns 403.

## 4. Navigation tree per role

Items in brackets appear only when the matching permission is held.

- **Viewer**: Home; Ask (Chat, Agent workspace); Library (Documents, Collections, Graph
  explorer); Activity (Reports: overview, usage, feedback). Profile menu: Profile.
- **Member**: Viewer tree plus Saved and verified answers.
- **Developer**: Member tree plus Quality (Evaluations, Pipeline explorer) and Admin >
  Developer (API keys, Webhooks, Service accounts). Reports are added (F15).
- **Reviewer**: Viewer tree plus Quality (Evaluations), Reports with answer quality, source
  health and knowledge gaps, and Feedback review.
- **Admin, Owner**: everything above plus the admin area with all six groups; Connectors in
  Knowledge. Owner additionally sees Billing, organization security policy actions and the
  danger zone on `/admin/organization`.
- **Security admin**: Profile menu; Admin > Security centre, Audit log, Team (read).
- **Billing admin**: Profile menu; Admin > Billing, Usage, Quotas and limits.

## 5. One settings model

| Kind         | Where                                  | Examples                                                           |
| ------------ | -------------------------------------- | ------------------------------------------------------------------ |
| Personal     | Profile menu > Profile and preferences | Name, avatar, password, language, answer defaults, MFA             |
| Organization | Admin area, one page per topic         | Organization profile, security policy, billing, model keys, quotas |

Rule: a setting is stored and edited in one place; other pages link to it. Security Center
links to the policy page instead of duplicating its tabs.

## 6. Naming rules and glossary

- Name the task or the thing, not the feature behind it: "Model keys", "Who can access
  what", "Failed jobs", not "Org Memory" or "Agent Governance" (rename to "Organization
  memory" and "Agent tools and approvals").
- No ticket, feature or version identifiers in labels.
- Sentence case. One noun per concept across the app (for example "document", "source",
  "connector" each defined once).
- One glossary namespace in `src/i18n/messages/*.json` (`glossary.*`) used by navigation
  labels, page titles and landing cards in all four locales (EN, DE, ES, FR) plus fa and ar.
- Landing cards get their own one-line description instead of the shared generic text (F9).

## 7. Redirect map from old routes

All redirects are permanent for one release, then removed. Routes not listed keep their path.

| Old route                                        | New route                                                      | Reason                         |
| ------------------------------------------------ | -------------------------------------------------------------- | ------------------------------ |
| `/admin/audit`                                   | `/admin/audit-logs`                                            | Duplicate page (F1)            |
| `/settings/connectors`, `/settings/connectors/*` | `/connectors`, `/connectors/*`                                 | Duplicate page (F1)            |
| `/settings?tab=profile`                          | `/user/profile`                                                | One home for personal settings |
| `/settings?tab=organization`                     | `/admin/organization`, with links to moved sections (below)    | Organization settings in admin |
| `/settings?tab=security`                         | `/admin/security-policy` (new route over existing tab content) | Organization settings in admin |
| `/settings?tab=billing`                          | `/admin/billing` (new route over existing tab content)         | Organization settings in admin |
| `/settings`                                      | `/admin` (owner, admin), `/user/profile` (others)              | Settings split removed         |
| `/admin/monitoring`, `/admin/system-health`      | `/admin/observability?tab=...`                                 | Merged health overview (F5)    |
| `/rag-pipeline`, `/pipeline-explorer`            | keep path; add navigation entry                                | F12                            |
| `/knowledge`                                     | keep path; add `APP_ROUTES` entry and navigation entry         | F11                            |

New route names above are proposals and may change with the design.

New routes with no old route to redirect from (screens that exist but are not mounted, F20):
`/admin/model-profiles`, `/admin/retrieval`, `/admin/response-policy`.

The `/settings?tab=organization` tab is split across three pages, so one redirect target is
not enough. Each section gets its own target, using an anchor on the new page:

| Section in the old organization tab | New location                          |
| ----------------------------------- | ------------------------------------- |
| Organization profile                | `/admin/organization#profile`         |
| Workspace defaults                  | `/admin/organization#workspace`       |
| Danger zone (owner only)            | `/admin/organization#danger-zone`     |
| Ingestion defaults                  | `/admin/ingestion#ingestion-defaults` |
| Chunking profiles                   | `/admin/ingestion#chunking-profiles`  |
| Prompt templates                    | `/admin/retrieval#prompt-templates`   |

The tab has no per-section URL today, so the redirect itself still lands on
`/admin/organization`. That page shows a short "Moved" block linking to the ingestion and
retrieval anchors above for one release, so bookmarks to chunking profiles or prompt
templates are one click from their new home. Anchor names are proposals.

The danger zone stays owner-only on `/admin/organization`: `OrganizationSettingsTab` renders
`DangerZoneSection` only when `isOwner`, and the new page keeps that check, so admins see the
page without it. The tab's "Admin controls" section (a link to `/admin`) is dropped, because
the admin landing page replaces it.

Scope of the map:

- Detail routes follow their parent: `/documents/[documentId]`, `/graph/entities/[entityId]`,
  `/evaluations/runs/[runId]`, `/reports/[section]`, `/workspace/agent/[runId]/trace`,
  `/connectors/[connectionId]` and `/connectors/new/[providerKey]` keep their paths and sit
  in the group of their parent page. The `/settings/connectors/*` children redirect as
  listed above.
- Shared links (`/chat/shared/[token]`, `/chat/answer-shared/[token]`) keep their paths so
  links already sent stay valid; they appear in Activity.
- Public, sign-in and legal routes (inventory section 5) are not part of this proposal and
  keep their paths.

## 8. Search and command palette

- The palette indexes every page and every setting (label, group, synonyms from the
  glossary), not only the first 12 sidebar entries (F17).
- Results are filtered with the same guard as navigation: a page the user cannot open is
  never offered.
- Existing document and chat-session results stay.
- Keyboard: unchanged shortcut; results grouped by User area, Admin area, Settings.

## 9. Decisions needed from the owner

1. Accept the six admin groups and names, or change them.
2. Accept the Developer, Security admin and Billing admin entry points (needs guard change
   from role list to permission).
3. Merge Observability, Service monitoring and System health into one page, or only group
   them.
4. Move Billing under Usage and cost (and out of Settings).
5. Treat `/admin/error-probe` as developer-only or remove it.
6. Approve the redirect map and the one-release redirect window.
7. Mount the three unmounted screens (model profiles, retrieval profiles, response policy;
   F20) under AI and models, or retire them.

## 10. Acceptance

The navigation is accepted when each role completes its task list in
[V1_6_0_UI_FINDINGS.md](V1_6_0_UI_FINDINGS.md) section 3 without typing a URL, and no
navigation entry leads to a forbidden page for the role that sees it.
