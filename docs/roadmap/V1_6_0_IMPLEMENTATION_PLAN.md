# v1.6.0 — UI/UX Redesign: Implementation Plan

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Planned (visual design to be provided by the owner; this plan covers preparation,
  structure, and delivery method)
- `Last Updated`: 2026-12-02
- `Baseline`: `develop` at `852dcb93`
- `Related Docs`: [V1_X_ROADMAP_OVERVIEW.md](./V1_X_ROADMAP_OVERVIEW.md),
  [V0_7_0_FRONTEND_PERFORMANCE.md](./V0_7_0_FRONTEND_PERFORMANCE.md),
  [../../frontend/README.md](../../frontend/README.md)

## 1. Purpose

Make the application understandable without training: a user knows where to ask, where
their documents are, and what an answer is based on; an administrator finds a setting by its
purpose, not by its feature name. The visual design comes from the owner. This plan fixes the
information architecture, the component and token groundwork, and the page-by-page delivery,
so the design can be applied without rework.

## 2. Constraints

- Stack stays: Next.js App Router, React, Tailwind, TanStack Query, Zustand, React Hook Form,
  Zod. No new component or state library without approval.
- Role-aware and organization-aware behaviour is preserved; a redesign never makes an
  owner-only or admin-only surface visible or actionable for a lower role.
- Every data screen keeps loading, empty, error, forbidden, and rate-limit states.
- Accessibility level from F177 is kept or raised (keyboard, focus, landmarks, contrast).
- Four locales (EN, DE, ES, FR) plus the fa/ar font handling stay working.
- Performance budgets from `0.7.0` hold (bundle size, route-level code splitting).
- Routes keep working: a moved page leaves a redirect for one release.
- Frontend coverage gate stays at 100%.

## 3. Work packages

R16-01 and R16-02 need no design and can start at any time. R16-03 onward start when the
design arrives.

### R16-01 — Inventory and findings

- Generated inventory `docs/roadmap/V1_6_0_UI_INVENTORY.md`: every route under
  `frontend/src/app`, its navigation entry, the roles and permissions that see it, its
  feature flag, and its primary task. Produced by a script
  (`frontend/scripts/route-inventory.mjs`) so it can be regenerated.
- Findings list from a walkthrough per role (viewer, member, developer, admin, owner):
  duplicated entry points, pages named after internal features, dead ends, inconsistent
  states, settings split across pages.
- Task list per role: the five to ten things each role most often does, used as the
  acceptance test for the new navigation.

### R16-02 — Information architecture proposal

A proposal for the owner to accept or change before design work is applied.

- User area, by task: **Ask** (chat, agent workspace), **Library** (documents, collections,
  saved and verified answers), **Activity** (history, shared items).
- Admin area, grouped by purpose instead of one flat list of feature pages:

  | Group | Contains (existing pages) |
  |---|---|
  | People and access | Team, roles and permissions, access debugger, SSO, SCIM, service accounts, API keys |
  | Knowledge | Connectors, taxonomy, chunking profiles, document trust, deletion, failed jobs |
  | AI and models | Model keys (R11-11), model profiles, provider settings and diagnostics, RAG profiles, response policy, agent tools and approvals, MCP |
  | Quality | Evaluations, quality gates, A/B tests, safety evaluations, feedback review, trust analytics |
  | Usage and cost | Usage dashboard, adoption report, quotas, billing |
  | Operations | Observability, provider health, status and incidents, feature flags, audit log, troubleshooting bundle |

- One settings model: personal settings under the profile menu, organization settings under
  the admin area; no setting appears in both.
- Naming rules: page names describe the task ("Model keys", "Who can access what"), no
  internal feature names or IDs; one glossary in the i18n files.
- Search and command palette cover every page and setting, permission-filtered.
- Deliverable: `docs/roadmap/V1_6_0_INFORMATION_ARCHITECTURE.md` with the navigation tree per
  role and the redirect map from old routes.

### R16-03 — Design intake

- Map the provided design to tokens (colour, type, spacing, radius, shadow, motion) in the
  Tailwind theme; no hard-coded values in components.
- Gap list: screens and states in the product that the design does not cover (admin tables,
  empty and error states, forbidden, rate limit, long content, RTL), sent back to the owner
  as questions before build.
- Decide light and dark behaviour and density (comfortable, compact) for data-heavy admin
  pages.

### R16-04 — Shell and navigation

- Application shell: sidebar or top navigation per the design, workspace switcher, global
  search, help entry, notifications; responsive behaviour from F179.
- Navigation built from one typed definition (label key, route, required permission, feature
  flag, group), used by the sidebar, the command palette, breadcrumbs, and the route
  inventory, so they cannot disagree.
- Admin landing page: the groups from R16-02 with a short description of each, status badges
  for items needing attention (failed jobs, pending approvals, invalid model key).
- Tests: navigation per role (unit), protected-route behaviour and redirects (Playwright).

### R16-05 — Shared components and states

- Refactor shared UI under `frontend/src/components` to the tokens: buttons, inputs, selects,
  tables (sorting, pagination, column visibility, bulk actions), cards, tabs, modals and
  drawers (focus traps kept), toasts, badges, skeletons.
- One implementation each for loading, empty, error, forbidden, and rate-limit states, with
  guidance text that says what the user can do next.
- Form pattern: inline validation from Zod, unsaved-changes guard, destructive-action
  confirmation, secret inputs (write-only, masked).
- Storybook is not present; if a component catalogue is wanted, it needs approval as a new
  dev dependency. Otherwise a `/dev/components` route in development builds only.

### R16-06 — Pages, in order

Each page ships on its own, behind a `ui_redesign` flag (org-scoped, F159), with tests, so
the old and new layouts can be compared and rolled back.

1. Chat and answer view: question input, scope selector, answer with citations, trust panel
   as progressive disclosure (summary first, details on demand), activity timeline.
2. Documents and collections: upload flow and status, document page (preview, versions,
   related documents from R14-09), bulk actions.
3. Onboarding and empty states (F327), help center entry points (F180).
4. Admin groups in the order of use: People and access, AI and models, Knowledge, Usage and
   cost, Quality, Operations.
5. Settings (profile, security, organization).
6. Public and legal pages only if the design covers them (the public site redesign is tracked
   separately).

### R16-07 — Clarity checks

- Task-based check against R16-01: each role completes its tasks from a cold start; record
  where a task took more than one wrong turn.
- Copy review: labels, helper text, and error messages in plain language, all four locales.
- Accessibility audit: automated (axe in Playwright) on every redesigned route plus a manual
  keyboard and screen-reader pass on the shell, chat, and one admin table.
- Performance check against the `0.7.0` budgets; visual regression snapshots (Playwright) for
  the shell and key pages in light and dark, LTR and RTL.

### R16-08 — Rollout and cleanup

- Enable `ui_redesign` per organization, then by default; keep the old layout one release.
- Remove the old components and the flag; keep the redirects one further release.
- Update `frontend/README.md`, `README.md` screenshots, the in-app help content, and
  `docs/CHANGELOG.md`.

## 4. What is needed from the owner

| Item | Needed for |
|---|---|
| The visual design (screens, components, tokens) | R16-03 onward |
| Accept or change the information architecture | R16-04 |
| Priority order of pages, if different from R16-06 | R16-06 |
| Whether a component catalogue (Storybook) is wanted | R16-05 |
| Brand assets and tone of voice for copy | R16-07 |

## 5. Exit criteria

- Every route is reachable from the new navigation, or redirected, for every role that could
  reach it before; none is reachable by a role that could not.
- Each role completes its task list (R16-01) without assistance.
- Accessibility, performance, and coverage gates hold; four locales complete.
- The old layout and the flag are removed.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Design does not cover admin and edge states | Gap list in R16-03 before build |
| Navigation change hides a permissioned page or exposes one | One typed navigation definition; per-role tests |
| Large change set breaks existing tests | Page-by-page delivery behind a flag |
| Renamed pages confuse existing users | Redirects, a "what moved" note in the help center, search covers old names |
