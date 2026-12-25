# V1.6.0 app and admin console design brief

**Status: ACCEPTED as page specification.** Where it differs from [APP_UI_REDESIGN_PLAN.md](APP_UI_REDESIGN_PLAN.md), the plan wins. This document tells a design agent (human or AI) how to
redesign the signed-in Rudix application. It sets the main workflow, the navigation and its
order, and the content of every user page. The admin console and settings pages are specified
one by one in [V1_6_0_ADMIN_CONSOLE_PAGES.md](V1_6_0_ADMIN_CONSOLE_PAGES.md). Nothing here is
implemented yet.

This brief **replaces the grouping in section 3 of
[V1_6_0_INFORMATION_ARCHITECTURE.md](V1_6_0_INFORMATION_ARCHITECTURE.md)** and answers its
open decisions (section 9 below). Findings F1–F20 referenced here are in
[V1_6_0_UI_FINDINGS.md](V1_6_0_UI_FINDINGS.md). The public website is covered by
`V1_6_0_PUBLIC_SITE_DESIGN_BRIEF.md` (branch `docs/redesign-briefs`); creating new
organizations by `38_MULTI_TENANT_ORGANIZATION_PROVISIONING.md` (branch `docs/redesign-briefs`).

## 1. Product idea in one paragraph

Rudix is a place to **ask questions about your organization's knowledge and trust the
answer**. So the product opens on **Chat**. From Chat a user can bring knowledge in (upload a
file or connect a source), watch it become ready, ask about it, and check the answer against
the exact source. Everything else (library, saved answers, insights, administration) supports
that loop and sits one click away, never in front of it.

## 2. The core workflow

### 2.1 First day for an organization owner

1. Accept the invitation, set password and MFA (see the tenancy document).
2. Land in **Chat**. The empty chat shows a **Get started** panel with three cards:
   - **Upload files**: drop files straight into chat.
   - **Connect a source**: Google Drive, Confluence, SharePoint/OneDrive, Notion.
   - **Try sample documents**: loads the sample set (owners and admins, when enabled).
3. While files index, chat shows a progress card per file (Uploaded → Reading → Indexed, or
   Failed with the reason and Retry). The user can keep typing.
4. When the first file is ready, chat suggests three starter questions generated from it and
   scopes the next question to that file ("Asking about: Travel policy.pdf ✕").
5. The answer shows citations; clicking one opens the source at the cited page beside the
   answer. A "Was this right?" prompt appears on the first answer only.
6. The panel then offers the next steps: **Invite your team**, **Connect another source**,
   **Set up single sign-on** (owners and admins).

### 2.2 Every day for a member

Open Rudix → Chat with recent conversations on the left → ask (whole library, or a chosen
collection, file or connected source) → read the answer and sources → save, share or give
feedback. Uploading a file from chat works the same as on the first day.

### 2.3 Testing a connector through chat (admins)

1. Admin connects a source (wizard opens in a side panel from Chat, or from Admin › Sources ›
   Connectors).
2. After the first sync, the connection card shows **Test in chat**. It opens a new chat
   scoped to that connection, with a banner "Testing: Confluence – Engineering space" and
   suggested questions from the synced items.
3. Each answer shows which synced items were used. A not-found answer offers "Check what was
   synced" (link to the connection's sync runs) so the admin can fix the scope.
4. The banner has **Done testing** (returns to normal scope) and **Report a problem** (opens
   the connection page at Recent errors).

### 2.4 Why this workflow

- Value first: the user's first minute produces an answer from their own document.
- One place to learn: Chat is where users spend most of their time, so setup happens there,
  not in a separate wizard they never revisit.
- Trust by default: every answer shows sources; testing a connector is the same action as
  using it.
- Administration stays reachable but out of the way: owners finish identity, team and policy
  setup from the admin console when they are ready.

## 3. Navigation

### 3.1 Main sidebar (everyone), in this order

| # | Item | Route | Contents | Who |
|---|---|---|---|---|
| 1 | **Chat** (home) | `/chat` | New chat, conversation history (search, rename, delete), shared items | `chat:use` |
| 2 | **Library** | `/library` (new, tabs over existing pages) | Files (`/documents`), Collections (`/collections`), Connected sources (`/connectors`, read-only list for non-admins), Knowledge graph (`/graph`, when enabled) | `documents:view` |
| 3 | **Saved answers** | `/knowledge` | My saved answers, verified answers of the organization | members and above |
| 4 | **Agent tasks** | `/workspace/agent` | Multi-step tasks, approvals, trace replay | `agents:use`, agents flag |
| 5 | **Insights** | `/insights` (new, over `/dashboard` and `/reports`) | Overview (today's dashboard), Reports | workspace roles |
| 6 | **Quality** | `/evaluations` | Evaluations, A/B tests, pipeline explorer | reviewer, developer, admin, owner |

Bottom of the sidebar:

- **Admin console** (owners, admins, and narrow roles with an admin permission; see 3.3).
- **Help** (help centre, keyboard shortcuts, getting-started checklist, status, changelog).
- **Workspace switcher** with the list of the user's organizations (needs the new
  `GET /auth/organizations`, tenancy document section 4.6).
- **Profile menu**: Profile and preferences, Notifications, Sign out.

Rules: an item the user cannot open is **hidden, not greyed out** (fixes F3). Chat history is
inside the sidebar under Chat, so the first screen shows recent conversations.

### 3.2 Landing page after sign-in

- Default `/chat` for everyone with `chat:use`.
- Users without chat (security admin, billing admin) land on their first admin page.
- The existing `landing_page` preference (`/me/preferences`) becomes a real setting in
  Profile › Preferences with options Chat (default), Library, Insights; login honours it.
- Every "back to dashboard" link (about 25 forbidden states, `/forbidden`, onboarding) points
  to `/chat`.

### 3.3 Admin console groups, in this order

Ordered by what a new owner needs first, then by how often admins use it.

| # | Group | Pages |
|---|---|---|
| 0 | **Overview** | Admin home: setup progress, items needing attention, key numbers |
| 1 | **People** | Members and invitations; Roles and permissions; Access checker; Single sign-on and provisioning |
| 2 | **Sources** | Connectors; Upload and processing; Metadata fields; Source health; Verified answers; Organization memory |
| 3 | **AI and answers** | Models and keys; Answer settings; Agents and tools; Slack and Teams |
| 4 | **Insights** | Usage and cost; Adoption; Answer quality; Feedback review; Safety tests; Knowledge graph health |
| 5 | **Security** | Security overview; Security policy; Audit log; Data export and deletion |
| 6 | **Developers** | API keys; Service accounts; Webhooks |
| 7 | **Organization** | Organization profile; Workspace defaults; Plan and billing; Quotas and limits; Email; Feature flags |
| 8 | **System** | Health and status; Incidents; Search index; Troubleshooting bundle |

Settings no longer live on a separate `/settings` page: organization settings are group 7
(Organization) and group 5 (Security policy); personal settings are in the profile menu
(fixes F6, F18). Every page is specified in
[V1_6_0_ADMIN_CONSOLE_PAGES.md](V1_6_0_ADMIN_CONSOLE_PAGES.md).

Admin console layout: a second-level sidebar with the groups above (collapsible), page title
with one-line purpose, breadcrumbs (Admin › Group › Page), and a search box that finds any
admin page or setting by name or synonym.

### 3.4 Narrow roles

| Role | Sees |
|---|---|
| Developer | Main sidebar plus Admin › Developers (API keys, service accounts, webhooks) (fixes F2) |
| Security admin | Admin › Security (all) and People › Members (read only) (fixes F3) |
| Billing admin | Admin › Organization › Plan and billing, Quotas and limits; Admin › Insights › Usage and cost (fixes F3) |
| Reviewer | Main sidebar plus Admin › Insights › Feedback review (list, view, triage; no export, metrics or redact) |

The route guard accepts a permission in place of the owner/admin role list. One typed
navigation definition (label key, route, permission, flag, group, synonyms) feeds the sidebar,
the admin sidebar, the command palette, breadcrumbs and the route inventory.

## 4. App shell

- **Left sidebar** 264 px, collapsible to icons (72 px); on mobile a drawer.
- **Top bar** (slim, 56 px): page title or breadcrumb, global search (Ctrl/Cmd+K), help,
  notifications bell, profile avatar.
- **Command palette** indexes every page, admin page and setting the user may open, plus
  recent files and chats (fixes F17).
- **Notifications**: unread count, list, mark read, preferences (exists).
- **Banners** (top of content, one at a time, most important first): workspace suspended,
  MFA enrolment required, plan limit reached, service incident.
- **Getting started** checklist is a section of the Chat empty state and of Admin › Overview,
  not a floating card over content.

## 5. Visual and interaction rules

- Calm, official, readable: neutral surfaces, one accent colour, status colours only for
  status. Light and dark themes; follow system by default with a manual choice in profile.
- Density: comfortable for user pages, compact option for admin tables (remember per user).
- Typography: 14–15 px UI text, 16 px chat answers with 1.6 line height; answer measure
  max 760 px.
- Every data screen designs five states: loading (skeleton), empty (what this is, and the
  first action), error (what happened, retry, request ID), forbidden (why, who to ask), rate
  limited (when to retry).
- Forms: inline Zod validation, unsaved-changes guard, destructive actions confirmed by typing
  the name, secrets write-only and masked, "last changed by … on …" under policy forms.
- Tables: search, filters as chips, sort, pagination, column choice, bulk actions with a count,
  row click opens a detail drawer, export where it exists today.
- Six languages including Arabic and Persian (right to left); no text in images.
- Accessibility WCAG 2.2 AA; keyboard for everything; focus traps in dialogs and drawers.

## 6. User pages in detail

### 6.1 Chat `/chat`

**Layout:** sidebar (conversations) | conversation | evidence panel (opens on demand,
420 px, a drawer on small screens).

**Empty state (new chat):** greeting, the Get started panel (section 2.1) until the
organization has an indexed source, then three starter questions based on recent files,
and recent conversations.

**Composer:**
- Text box with Ctrl/Cmd+Enter to send; stop button while generating.
- **Attach** button and drag-and-drop on the whole conversation: uploads go through the
  existing upload API with the same limits (PDF, TXT, DOCX; size limit from
  `NEXT_PUBLIC_MAX_UPLOAD_SIZE_MB`), into the user's default collection unless chosen, and
  each file shows an inline indexing card. Needs `documents:upload`; hidden otherwise.
- **Scope chip** next to the box: "All sources" by default; menu with Collection, Files,
  Connected source, and "No documents (general answer)". Selected items appear as removable
  chips. Today's "Context (n)" modal becomes this menu.
- **Options** (gear): answer language (Auto, match question, specific language), number of
  sources, re-ranking, agent mode (when enabled). Defaults come from Profile › AI defaults.
- Footer note: "Answers can be wrong. Check the sources."

**Answer turn:** streaming status line (Finding sources → Ranking → Writing → Checking
citations), answer text, citation chips, warnings (low confidence, not found with a hint,
outdated source, conflicting sources, fallback model), suggested verified answer card, and
actions: Copy, Helpful / Not helpful, Regenerate, Save, Share, **Why this answer?** (opens the
trust details).

**Evidence panel:** opens on a citation: the source preview at the cited page with the
excerpt highlighted, previous/next citation, freshness warning, open original, download
(when allowed), open in Library. Use the existing citation preview drawer here (today it is
only used outside the chat page).

**Trust details (Why this answer?):** summary first (confidence level in words, number of
sources, verification result), then expandable sections (claims and support, conflicts,
how the question was understood, search method, sources selected, model used, policy
applied, checks run, reused results, related sources). "Expert view" toggle for the
technical sections (retrieval diagnostics, planner, tool calls, graph). Save as verified
answer and Report a problem in its header.

**Feedback:** one-click helpful / not helpful; "not helpful" asks for a category (wrong
answer, wrong or missing citation, missing or outdated source, unclear, should have said
not found) and an optional comment.

**Conversation header:** title (rename inline), Share (organization or specific people,
expiry, optional password, revoke), Export as Markdown, Copy transcript, Delete.

**Connector test mode:** banner from section 2.3.

### 6.2 Library `/library`

One page, four tabs, so "where is my knowledge" has one answer.

- **Files** (today `/documents`): overview numbers (total, ready, processing, failed),
  Upload (drag and drop, multiple, collection, language, retention class, tags, notes),
  search and filters (status, type, quality, freshness), table with status badges in words,
  row actions (open, ask in chat, download, reprocess, add to collection, delete), bulk
  actions. File page keeps its tabs: Overview, Content (chunks), Problems, Versions,
  Metadata, Related files; header actions Ask in chat, Reprocess, Delete; trust and review
  card; original preview.
- **Collections**: cards with name, description, file count, owner; create, edit, add files,
  ask in chat with this collection.
- **Connected sources**: list of connections with status and last sync for everyone with
  library access; "Ask in chat" per connection; admins also see Connect and Manage (links to
  Admin › Sources › Connectors).
- **Knowledge graph** (when enabled): search entities, relationships with evidence, entity
  page.

Redirects: `/documents`, `/collections`, `/graph` keep working (they open the matching tab).

### 6.3 Saved answers `/knowledge`

Tabs: My saved answers, Verified answers (organization). Card: question, answer summary,
sources, owner, status (verified, needs review, expiring, deprecated), last reviewed. Actions:
open, ask again, share; reviewers and admins also review, deprecate, restore, duplicate.

### 6.4 Agent tasks `/workspace/agent`

List of runs (status, task, started by, steps, cost), new task, run page with plan, tool
calls, approvals (approve, reject, request changes for allowed roles), result, trace replay
and share. Budget usage shown per run.

### 6.5 Insights `/insights`

- **Overview** (today's dashboard): numbers (files, ready files, questions asked, average
  confidence), latest files, recent activity, quick actions (new chat, upload). Owners and
  admins additionally see usage and cost summary (link to Admin › Insights). Plan banner for
  billing roles. Date range presets.
- **Reports**: the existing report sections, filtered by role.

### 6.6 Quality `/evaluations`

Evaluation sets and runs, run comparison, quality gates, A/B tests (tab), pipeline explorer
(tab). Empty state explains what an evaluation is and links to the default CI set.

### 6.7 Profile and preferences `/user/profile`

Sections: Account (name, email, role, avatar, password), Security (MFA, active sessions,
sign out everywhere), Preferences (language, time zone, theme, landing page, density),
AI defaults (number of sources, re-ranking, confidence threshold, expert view), Notifications
(processing alerts, evaluation reports, security warnings, channel choices), Delete account
(when allowed).

## 7. Getting-started checklist (new steps)

Shown in the Chat empty state for everyone and in Admin › Overview for owners and admins;
each step is detected automatically where possible.

| Step | Who | Done when |
|---|---|---|
| Add your first file or source | all with upload or connectors | A file or connection exists |
| Wait until it is ready | all | First file indexed |
| Ask your first question | all | First answer |
| Open a source from an answer | all | First citation opened |
| Invite your team | owner, admin | First invitation sent |
| Verify your domain and set up single sign-on | owner, admin | Domain verified (SSO optional) |
| Review security policy | owner, security admin | Policy page saved once |

The intro tour (intro.js) is reduced to four stops: Chat composer, Attach, Scope, Library.

## 8. What the design agent delivers

- App shell (expanded, collapsed, mobile), command palette, notifications.
- Chat: empty first-run state, empty with sources, streaming, answer with evidence panel,
  trust details, connector test mode, upload in progress and failed, forbidden and rate
  limited, mobile.
- Library tabs, file page, saved answers, agent tasks, insights, quality, profile.
- Admin console: Overview, the admin layout, and one table page, one form page and one
  detail drawer as templates, then each page in
  [V1_6_0_ADMIN_CONSOLE_PAGES.md](V1_6_0_ADMIN_CONSOLE_PAGES.md).
- All in light and dark, plus one right-to-left sample (Arabic) for Chat and one admin page.
- Token sheet (colour, type, spacing, radius, shadow, motion) for the app theme.

## 9. Decisions from the information architecture proposal

| Decision (IA section 9) | Answer in this brief |
|---|---|
| 1. Admin groups and names | Replaced by the nine groups in 3.3 |
| 2. Developer, security admin, billing admin entry points | Yes, as in 3.4 (guard by permission) |
| 3. Merge observability, monitoring, system health | Merge into one page with tabs: System › Health and status |
| 4. Billing under usage and cost | Billing lives in Organization › Plan and billing; usage and cost in Insights; they link to each other |
| 5. `/admin/error-probe` | Remove from navigation; keep only in development builds |
| 6. Redirect map, one-release window | Accepted; extended with the routes in this brief |
| 7. Mount unmounted screens | Mount: model profiles (Models and keys), retrieval profiles and response policy (Answer settings) |

The owner confirms these by accepting this brief.

## 10. Backend and frontend changes the design implies

Additive only; listed so the build plan can schedule them:

1. Login and SSO honour the `landing_page` preference; default becomes `/chat`.
2. Upload from chat uses the existing upload endpoint; chat polls or receives
   document status events for the inline cards.
3. Starter questions for a new file: a small endpoint or reuse of existing suggested-question
   logic (to be confirmed in the build plan; no invented feature).
4. Connected sources readable by non-admins (list, status, ask in chat), without
   management actions; management stays owner and admin.
5. `GET /auth/organizations` for the workspace switcher (tenancy document T5).
6. Guards by permission for narrow roles; reviewer exception for feedback review.
7. Redirects: `/dashboard` → `/insights`, `/reports` → `/insights?tab=reports`, `/settings` →
   Admin › Organization (admins) or profile (others), plus the map in the IA document.
8. The `ui_redesign` organization flag from the implementation plan gates every new screen.
