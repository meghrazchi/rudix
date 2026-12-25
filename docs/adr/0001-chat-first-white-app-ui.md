# ADR 0001: Chat-first, white, minimal application UI

- `Status`: Accepted
- `Date`: 2026-12-25
- `Decided by`: product owner (direction), implementation team (details)
- `Plan`: [../roadmap/APP_UI_REDESIGN_PLAN.md](../roadmap/APP_UI_REDESIGN_PLAN.md)

## Context

The signed-in application grew feature by feature. Verified on `develop` at `902c27cc`:

- The shell uses a tinted background (`#f5f4ff`) with a tinted sidebar, and 317 component files
  carry hard-coded colours, so no screen can be changed centrally.
- The sidebar lists features in the order they were built. Chat, the main task, is fifth.
  Connectors is last, and only for owners and admins.
- The admin start page is a wall of 32 cards with the same description on each. 15 admin pages
  are not linked from anywhere and three finished screens are not mounted at all
  (findings F9, F10, F20 in `V1_6_0_UI_FINDINGS.md`).
- Several pages answer the same question ("how is the system doing", "who can access what").

The owner asked for: a white background, a minimal interface that puts content first, chat as
the main function for users, connectors directly under chat with the connected ones listed, an
admin area with full control and a useful dashboard with key numbers and charts, the current
brand colour, and Glean's ease of use as the reference.

What Glean's public documentation confirms: New chat, projects and chat history are in the left
navigation; users have one place that shows their connected apps; connectors are one admin
page with a status overview (items synced, crawl rate, change rate) and warning signs; insights
rest on a few adoption ratios (coverage, activity, stickiness) with period and department
filters. It does not document its layout, so the layout below is our own.

## Decision

1. **Chat is home.** Sign-in lands on `/chat`. New chat is the first control in the sidebar.
2. **Connectors sit directly under Chat**, with the connected sources listed below the entry:
   provider icon, name, status. Everyone who may see a source sees it (existing
   `GET /connectors/available`); selecting one starts a chat limited to that source. Only owners
   and admins see Add and Manage.
3. **White surfaces.** Page, sidebar, top bar and cards are white. Grouping comes from space,
   type size and one thin border colour. No tinted page backgrounds, no decorative shadows or
   gradients.
4. **Same brand colour.** `#3525cd` stays the only accent, for primary actions, the active
   item, links and the first chart series. Green, amber and red mean status and nothing else.
5. **One token set** for the application (`--app-*`), used through Tailwind theme colours. New
   hard-coded colours fail a check.
6. **Two areas, one navigation definition.** A short user sidebar and an admin console with
   eight task groups, both generated from one typed definition that also feeds the command
   palette, breadcrumbs and route guards. Items a person cannot open are hidden, not greyed out.
7. **The admin start page is a dashboard**: what needs attention, key numbers with change
   against the previous period, a few charts, then shortcuts. Every number links to its page.
8. **Four page templates** (dashboard, list, form, detail) and one implementation of each
   state (loading, empty, error, forbidden, rate limited).
9. **Progressive disclosure**: a page shows the main task; expert options sit behind
   "Advanced" or "Details".
10. **Light theme only in this release.** Tokens are named by role so that a dark theme can be
    added later without touching components.

## Consequences

- Overlapping admin pages merge into tabs; every old route redirects for at least one release.
  No capability is removed.
- `ui_redesign`, the flag planned in `V1_6_0_IMPLEMENTATION_PLAN.md`, is **not** used. Keeping
  two shells and two navigations tested at 100% coverage would double the work of a product that
  has not been tagged 1.0 yet. Rollback is a revert of the page group's commits.
- Navigation is not a security boundary. Backend permissions stay the only authority, and
  route-guard tests per role are extended.
- Screens built in other open branches (evaluation runs 1.8.0, AI Protect 1.9.0) adopt the
  templates and the navigation definition when the branches meet.
- Tests that assert colours or the old navigation change; tests of behaviour do not.

## Alternatives considered

- **Restyle only, keep the navigation**: cheaper, but does not fix hidden pages or the card wall.
- **A new component library**: needs a new dependency and a rewrite of every page; the current
  stack covers what is needed.
- **Admin settings inside the user sidebar**: one level less, but it puts about 40 pages in front
  of people who came to ask a question.
