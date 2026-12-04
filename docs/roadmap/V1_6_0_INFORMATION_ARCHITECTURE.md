# V1.6.0 information architecture (proposal)

Work package R16-02. **Status: PROPOSAL. Nothing here is implemented and no route,
component or style has changed.** The owner accepts or changes this document before any
design is applied (R16-03 onward). Every page named below exists today; the findings
(F1 to F19) and role task lists are in [V1_6_0_UI_FINDINGS.md](V1_6_0_UI_FINDINGS.md) and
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

| Group             | Contains (route)                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| People and access | Team (`/admin/team`), Roles (`/admin/roles`), Who can access what (`/admin/permissions`, Access Management), Access debugger (`/admin/access-debugger`), Access report (`/admin/permissions-access`), Single sign-on (`/admin/sso`), User provisioning (`/admin/scim`), Service accounts (`/admin/service-accounts`), API keys (`/admin/api-keys`), Webhooks (`/admin/webhooks`)                                                     |
| Knowledge         | Connectors (`/connectors`), Metadata fields (`/admin/taxonomy`), Freshness thresholds (`/admin/freshness-thresholds`), Verified answers (`/admin/verified-answers`), Document deletion (`/admin/documents/deletion`), Failed jobs (`/admin/failed-jobs`), Source health (`/admin/source-health`), Vector index (`/admin/vector-index`), Data portability (`/admin/portability`)                                                      |
| AI and models     | Model keys (`/admin/model-keys`), Model provider (`/admin/model-provider`), Model diagnostics (`/admin/model-diagnostics`), Retrieval and answer profiles (Settings RAG and prompt sections), Response policy, Agent tools and approvals (`/admin/agent-policy`, `/admin/chat-tools`, `/admin/governance`), External tools (MCP, `/admin/mcp`), Organization memory (`/admin/memory`), Chat and Slack and Teams bots (`/admin/bots`) |
| Quality           | Evaluations and quality gates (`/evaluations`), A/B tests, Safety evaluations (`/admin/safety-evals`), Feedback review (`/admin/feedback-review`), Answer trust (`/admin/trust-analytics`), Question analytics (`/admin/query-analytics`), Graph health (`/admin/graph-observability`)                                                                                                                                               |
| Usage and cost    | Usage (`/admin/usage`), Adoption (`/admin/usage-adoption`), Quotas and limits (`/admin/quotas`), Billing (Settings Billing tab, moves here)                                                                                                                                                                                                                                                                                          |
| Operations        | Health overview (`/admin/observability`, `/admin/monitoring`, `/admin/system-health` merged into one page with tabs), Status and incidents (`/admin/status`), Feature flags (`/admin/feature-flags`), Audit log (`/admin/audit-logs`), Security centre (`/admin/security-center`), Email (`/admin/email`), Troubleshooting bundle (`/admin/troubleshooting-bundle`), Onboarding checklist (`/admin/onboarding`)                      |

Not listed on purpose: `/admin/error-probe` (a test probe; move behind developer mode or
remove) and `/admin/audit` (alias, see section 7).

Organization settings (`/settings` Organization and Security tabs) become pages in People
and access (organization profile) and Operations (security policy). `/settings` itself stays
as a redirect to the admin landing page for one release.

### Narrow roles

| Role           | Sees                                                                                                             |
| -------------- | ---------------------------------------------------------------------------------------------------------------- |
| Developer      | User area, plus a "Developer" group in the admin area limited to API keys, Webhooks, Service accounts (fixes F2) |
| Security admin | Admin area limited to Security centre, Audit log, Team (read) (fixes F3)                                         |
| Billing admin  | Admin area limited to Billing, Usage, Quotas and limits (fixes F3)                                               |

This needs the route guard to accept a permission in place of the owner/admin role list. It
is a navigation and guard change only; backend permissions already exist.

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
  Knowledge. Owner additionally sees Billing and organization security policy actions.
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
| `/settings?tab=organization`                     | `/admin/organization` (new route over existing tab content)    | Organization settings in admin |
| `/settings?tab=security`                         | `/admin/security-policy` (new route over existing tab content) | Organization settings in admin |
| `/settings?tab=billing`                          | `/admin/billing` (new route over existing tab content)         | Organization settings in admin |
| `/settings`                                      | `/admin` (owner, admin), `/user/profile` (others)              | Settings split removed         |
| `/admin/monitoring`, `/admin/system-health`      | `/admin/observability?tab=...`                                 | Merged health overview (F5)    |
| `/rag-pipeline`, `/pipeline-explorer`            | keep path; add navigation entry                                | F12                            |
| `/knowledge`                                     | keep path; add `APP_ROUTES` entry and navigation entry         | F11                            |

New route names above are proposals and may change with the design.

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

## 10. Acceptance

The navigation is accepted when each role completes its task list in
[V1_6_0_UI_FINDINGS.md](V1_6_0_UI_FINDINGS.md) section 3 without typing a URL, and no
navigation entry leads to a forbidden page for the role that sees it.
