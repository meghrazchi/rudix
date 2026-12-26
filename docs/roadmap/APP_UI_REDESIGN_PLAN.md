# Application UI redesign: plan

- `Status`: In progress (branch `feat/app-ui-redesign`)
- `Decision`: [../adr/0001-chat-first-white-app-ui.md](../adr/0001-chat-first-white-app-ui.md)
- `Detail`: [V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md](./V1_6_0_APP_AND_ADMIN_DESIGN_BRIEF.md) (user pages) and
  [V1_6_0_ADMIN_CONSOLE_PAGES.md](./V1_6_0_ADMIN_CONSOLE_PAGES.md) (every admin page)

The two briefs stay the page-by-page specification. **Where they differ, the ADR and this plan
win.** The differences: Connectors directly under Chat instead of inside Library; white surfaces,
light theme only; no `ui_redesign` flag; the dashboard in section 3.

## 1. Rules for every screen

1. The purpose is clear from the title and one line below it. One primary action per page.
2. White background, one border colour, 8 px spacing grid, radius 8 px, no shadow except on
   overlays. Text 14 to 15 px, page title 22 to 24 px, answers 16 px.
3. Content first: no hero panels, no explanatory cards above the data, no nested cards.
4. Words before jargon; the page names in the briefs. Advanced options are collapsed.
5. All five states, all six languages, right to left, keyboard, WCAG 2.2 AA contrast.
6. Works from 360 px wide. Tables scroll inside themselves, never the page.
7. No invented number: a tile without data says "No data yet" and what would create it.

## 2. Navigation

**User sidebar** (264 px, collapsible, drawer on small screens)

| Order | Entry | Contains |
|---|---|---|
| 1 | New chat (button) | |
| 2 | Chat | `/chat` |
| 3 | Connectors | Connected sources with status, at most 5, then "Show all"; Add and Manage for owners and admins |
| 4 | Library | Documents, Collections, Knowledge graph |
| 5 | Saved answers | `/knowledge` |
| 6 | Agent tasks | `/workspace/agent` |
| 7 | Insights | Overview (today's `/dashboard`), Reports |
| 8 | Quality | Evaluations, A/B tests, Pipeline (reviewer, developer, admin, owner) |
| | Recent chats | Scrolls below the entries; search, rename, delete |
| Bottom | Admin console, Help, Profile | Workspace switcher in the profile area |

**Admin console** (own sidebar with search and "Back to chat"): Overview, People, Sources,
AI and answers, Insights, Security, Developers, Organization, System. Pages as in the admin
brief. Developers, security admins, billing admins and reviewers see only their groups.

## 3. Dashboards

**Admin overview `/admin`**, period 7, 30 or 90 days, compared with the period before:

| Row | Content |
|---|---|
| 1 | Needs attention: failing or expired connectors, failed jobs, invalid model keys, pending approvals, limits above 80%, open incidents. Hidden when empty |
| 2 | Numbers: active people, questions asked, answered with sources (share), documents ready, estimated cost |
| 3 | Questions and active people over time (line); cost by model (bar) |
| 4 | Answer quality over time (line); questions without an answer (list, links to the gap report) |
| 5 | Connected sources with status and last sync; shortcuts |

At most five numbers and four charts. Charts use the installed `recharts`, load lazily, have a
text alternative and a table view. Existing endpoints are used first; a missing series gets one
additive, organization-scoped, permission-checked, cached endpoint. Each block loads and fails
on its own.

**User insights `/insights`**: own questions, saved answers, recent documents, and
organization-wide content only where the role allows it today.

## 4. Work packages

| Package | Content | Depends on |
|---|---|---|
| UI-01 | Tokens, colour check, shared components (button, input, table, tabs, drawer, dialog, badge, stat tile, chart frame), four templates, five states | - |
| UI-02 | One navigation definition, shell, user sidebar with connectors and recent chats, admin sidebar, command palette, guards, redirects, landing on chat | UI-01 |
| UI-03 | Chat: empty state, composer, scope by connector, answer, evidence, trust details | UI-02 |
| UI-04 | Admin overview dashboard, user insights | UI-02 |
| UI-05 | Library, documents, collections, graph, saved answers, agent tasks, connectors pages | UI-02 |
| UI-06 | Admin People, Security, Developers | UI-02 |
| UI-07 | Admin Sources, AI and answers | UI-02 |
| UI-08 | Admin Insights, Organization, System; quality and reports; profile | UI-02 |
| UI-09 | Remaining colours, languages, accessibility, responsive and right-to-left pass, performance budgets, screenshots, docs, help texts | all |

UI-03 to UI-08 touch separate folders and can run side by side.

## 5. Done when

- Every page reachable before is reachable by the same roles or redirects; none is reachable by a
  role that could not reach it. A test compares the route inventory per role.
- No hard-coded colour is left in application components (public and legal pages excepted).
  The evaluation pages follow after 1.8.0, which rewrites them.
- Each role completes its task list from `V1_6_0_UI_FINDINGS.md` in the end-to-end tests.
- Accessibility checks, bundle budgets, lint, types and the 100% coverage gate pass.

## 6. Risks

| Risk | Answer |
|---|---|
| A merged page loses a function | Each package lists every action of the old pages and ticks it off |
| Hidden entry mistaken for protection | Backend unchanged as authority; guard tests per role |
| Connector names reveal restricted sources | Only what `/connectors/available` returns for the caller; test per role |
| Heavy dashboard | Lazy charts, cached endpoint, independent blocks, bounded lists |
| Conflicts with open branches | This branch merges last; their screens adopt the templates then |
