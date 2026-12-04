# V1.6.0 UI findings and role task lists

Work package R16-01. Findings come from reading the code, not from running the app:
`frontend/src/lib/app-routes.ts` (route guards and sidebar), `ProfileMenu.tsx`,
`AdminLandingPage.tsx`, `AppShell.tsx` (command palette), the page components, and the
role-to-permission map in `backend/app/models/permissions.py`. The route data behind each
finding is in [V1_6_0_UI_INVENTORY.md](V1_6_0_UI_INVENTORY.md) (generated). Role names
follow the app: viewer, member, developer, admin, owner (plus reviewer, security admin,
billing admin where they matter).

## 1. How each role reaches things today

| Role                          | Sidebar                                                                                        | Profile menu                       | Notes                                                                                                       |
| ----------------------------- | ---------------------------------------------------------------------------------------------- | ---------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| viewer                        | Dashboard, Documents, Collections, Graph Explorer, Chat, Agent Workspace, Evaluations, Reports | Profile                            | Holds view and chat permissions only; no upload                                                             |
| member                        | same as viewer                                                                                 | Profile                            | Adds document upload and chat sessions                                                                      |
| developer                     | same, Reports shown disabled                                                                   | Profile                            | Holds API key, webhook and service account permissions, but no route to those pages (finding F2)            |
| admin, owner                  | same plus Connectors                                                                           | Profile, Settings, "Admin Console" | Admin console is one landing page with 32 cards in 5 sections                                               |
| security admin, billing admin | every workspace item shown disabled (no workspace permission)                                  | Profile only                       | Hold security centre or billing permissions, but `/admin` and `/settings` are owner/admin only (finding F3) |

## 2. Findings

Severity: **high** blocks a task, **medium** costs time or causes confusion, **low** is polish.

### Duplicated entry points

- F1 (medium) Same page, two URLs. `/admin/audit` and `/admin/audit-logs` render the same
  component; `/connectors` and `/settings/connectors` (list and new routes) render the same
  connector pages, while `/settings/connectors/[connectionId]` only redirects to
  `/connectors/{id}`. Only one of each is linked, so the other is a hidden duplicate that
  will drift.
- F4 (medium) Five overlapping admin pages for "who can do what": Roles and Permissions
  (`/admin/roles`), Access Management (`/admin/permissions`), Access Debugger,
  Permissions and Access Report (`/admin/permissions-access`), and the same report again
  as a report section (`/reports/permissions-access`).
- F5 (medium) Several pages answer "how is the system doing": Usage Analytics,
  Usage and Adoption (also a report section), Observability, Service Monitoring, System
  Health, Source Health (also a report section), Status and Incidents, and the Dashboard
  (which shows admin usage when `NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE` is on). An
  admin has no single place to start.
- F6 (low) Profile is reachable twice: `/user/profile` and the Profile tab of `/settings`
  (the first for every role, the second for owner/admin only).

### Pages named after internal features

- F7 (medium) The profile menu labels the admin entry "Admin Console" using the
  `adminUsage` message key, while the landing page is titled by its own key; the sidebar
  has no admin entry at all (the route is `hideInNav`).
- F8 (low) Names that describe a feature, not a task: "Org Memory", "Agent Governance",
  "Vector Index", "Pipeline Explorer" (and the route `/rag-pipeline`), "Access Management"
  versus "Roles and Permissions", "Safety Evaluations" versus "Evaluations".
- F9 (low) The landing card text is the same generic description for every card
  (`adminLanding.description`), so the cards do not help someone choose.

### Dead ends and hidden pages

- F2 (high) Developers hold `api_keys:*`, `webhooks:*` and `service_accounts:*`
  permissions, but those pages live under `/admin`, whose route guard allows owner and
  admin only. The permission exists, the page cannot be reached.
- F3 (high) Security admin and billing admin land on the profile page only. Security Center
  (`/admin/security-center`) and billing (Settings, Billing tab) are guarded by role at
  route level even though the matching permissions are granted to those roles. Their
  sidebar still lists every workspace item, but all of them are greyed out with a disabled
  reason (`buildNavigationItems` only hides `hideInNav` items; `AppShell.tsx` renders
  disabled entries), which is a dead end.
- F10 (high) 15 admin routes are not linked from the admin landing page: agent policy, chat
  tools, freshness thresholds, graph observability, MCP, onboarding, query analytics,
  service accounts, taxonomy, troubleshooting bundle, trust analytics, verified answers,
  webhooks, the error probe, and the `/admin/audit` alias (these 15 are all the unlinked admin routes). They are reachable only by URL
  or from another page. Full list in the inventory, section 3.
- F11 (medium) `/knowledge` (verified answers and knowledge cards) has no `APP_ROUTES`
  entry, so it has no route-level role guard and no navigation entry. It is also not
  covered by the sidebar-derived command palette.
- F12 (medium) `/rag-pipeline` (Pipeline Explorer) is hidden from the sidebar and linked
  only from a few evaluation and admin pages.
- F13 (low) `/evaluations/ab-tests` has no navigation entry; it is a deep link from
  Evaluations.

### Inconsistent states and access rules

- F14 (medium) Two access mechanisms. Route guards use role lists plus one optional
  permission; pages then re-check with role helpers (`canViewAdminUsage`,
  `canViewFeedbackReview`) or permission strings (`roles:view`, `model_credentials:view`).
  A page can be visible by route yet empty or forbidden by in-page gate.
- F15 (medium) Reports excludes the developer role at route level while developers hold
  the evaluation and audit permissions; the report sections add a third role list
  (personal, review, admin).
- F16 (low) Forbidden handling differs: some pages render `ForbiddenState`, route guards
  redirect to `/forbidden`, some pages redirect elsewhere.
- F17 (medium) Search covers only the role's enabled sidebar items (9 at most today; the
  palette caps at 12 in code) plus documents and chat sessions. No admin, settings or report page can be found from the command palette.

### Settings split across pages

- F18 (high) Organization settings live in at least four places: `/settings` (Profile,
  Organization, Security, Billing tabs), `/admin/*` (quotas, model provider, SSO, SCIM,
  feature flags, email), `/settings/connectors` and Security Center. "Security" appears
  both as a Settings tab and as an admin page, and Security Center links back into the
  Settings tabs.
- F19 (medium) Model configuration is split across Model Provider Settings, Organization
  model keys, Model Diagnostics, provider health (a section inside Observability), and
  prompt templates and chunking profiles (sections of the Settings Organization tab).
- F20 (high) Three built and tested screens are not mounted anywhere, so no role can reach
  them: `AdminModelProfilesPage` (model profiles, backend `/model-profiles`),
  `AdminAIResponsePolicyPage` (AI response policy, backend `/admin/ai-response-policy`) and
  `RagProfilesSection` (RAG profiles, backend `/rag-profiles`). No route file and no other
  component imports them; only their own tests do.

## 3. Task lists per role (acceptance test for the new navigation)

Each role must complete these from a cold start (signed in, no instructions).

### Viewer

1. Ask a question and read the cited sources.
2. Reopen an earlier conversation.
3. Find a document and open it at the cited page.
4. Browse a collection.
5. Read a shared answer or session link.
6. Give feedback on an answer.
7. Change own language and profile.

### Member (viewer tasks plus)

1. Upload a document and see when it is ready.
2. Ask a question limited to one collection or document.
3. Save or share an answer.
4. Run an agent task and read its result.
5. Open the saved or verified answers library.

### Developer (member tasks plus)

1. Create and revoke an API key.
2. Create a service account.
3. Register and test a webhook.
4. Run an evaluation and compare two runs.
5. Replay an agent trace.

### Admin

1. Invite, change the role of, or remove a team member.
2. Connect an external source and watch its sync.
3. See why a document failed and retry it.
4. Check who can access a document (access debugger).
5. Set model keys and choose models.
6. Review flagged answers and feedback.
7. Check usage, cost and quotas.
8. Configure SSO or SCIM.
9. Read the audit log.
10. Switch a feature on or off.

### Owner (admin tasks plus)

1. Change organization settings and security policy.
2. Manage billing and plan.
3. Assign admins and custom roles.
4. Export data or request deletion.
5. Check service status and incidents.

### Security admin and billing admin

1. Security admin: review audit log and security centre, adjust security settings.
2. Billing admin: view usage and invoices, manage the plan.
   These two roles currently cannot do either from the UI (F3); the new navigation must give
   them a working entry.
