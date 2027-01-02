# Frontend

Next.js frontend for Rudix. The current implementation includes an authenticated application shell, login session flows (accounts are created by admins; there is no self-registration), the Documents workspace at `/documents`, the Graph Explorer at `/graph`, and the Pipeline Explorer at `/rag-pipeline`.

## Stack

- Next.js App Router
- React + TypeScript
- Tailwind CSS v4
- TanStack Query
- React Hook Form + Zod
- Vitest + Testing Library
- Playwright

## Implemented Pages

- Public marketing routes (outside the authenticated app shell):
  - `/` landing page
  - `/product`
  - `/solutions`
  - `/security`
- `/pricing` (configurable/contact-placeholder packaging)
- `/contact` (validated contact/demo form)
- `/demo` (alias redirect to `/contact`)
- `/status` public service-status page backed by the public status API and linked from the footer/help menu
- `/changelog`
- `/login` credential-based sign-in form with auth-provider entry points
- `/signup` compatibility redirect to `/login` (self-registration is disabled; admins invite users)
- Account pages (0.9.0) under `src/app/[locale]/(public)/(account)/`, whose layout adds `ACCOUNT_NAMESPACES` to the public messages (marketing pages do not ship them); `noindex`, not listed in `config/static-public-routes.json`, disallowed in `robots.txt`:
  - `/forgot-password`: request a reset link (same confirmation for every address)
  - `/reset-password`: reads `#token=` from the fragment, removes it with `history.replaceState`, sets a new password (policy violations listed; invalid or expired link state)
  - `/verify-email`: submits the fragment token once; invalid or missing links offer a new link
  - `/accept-invite` (URL unchanged, now translated): reads `#token=` like the reset page (earlier links with `?token=` still work), sets the password, or reports that an existing account kept its password (`existing_account`)
  - `/login` links "Forgot password?" to `/forgot-password` unless `NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL` overrides it, and offers a new confirmation link on `403 email_not_verified`
  - client `src/lib/api/auth-account.ts`; Playwright `e2e/account-recovery.spec.ts` (stateful mocked backend in `e2e/fixtures/account-backend.ts`, runs on the route-gate server) and `e2e-integration/account-recovery.spec.ts` (real stack, reads `RUDIX_E2E_EMAIL_CAPTURE_DIR`)
- Multi-factor authentication (0.9.0, R09-02):
  - `/login` second step (`src/components/auth/MfaLoginStep.tsx`, loaded on demand; the login layout adds the `authMfa` namespace): 6-digit code (`inputmode="numeric"`, `autocomplete="one-time-code"`) or a recovery code, and the enrolment an `mfa_required` organisation asks for (QR, setup key, recovery codes once)
  - Settings → Security: `MfaSection` (status, enrol after a password prompt, QR from `qrcode.react` loaded with `React.lazy` only while enrolling, setup key with copy, recovery codes with copy and `.txt` download, regenerate, turn off), MFA grace days in the login policy, real active sessions
  - step-up: `src/lib/auth/step-up.ts`, `useStepUp()` (`src/lib/auth/use-step-up.tsx`, `StepUpHost` mounted by `ProtectedAppLayout`): on `403 step_up_required` it asks for a code, calls `POST /auth/mfa/step-up`, and retries once with `X-Rudix-Step-Up`; used by API keys, service-account tokens, team role changes, custom roles, the role matrix, SSO, and the login policy
  - owner-only "Reset MFA" in `/admin/people/members` (hidden for other roles and on your own row); `MfaEnrolmentBanner` during the grace period
  - client `src/lib/api/mfa.ts`; Playwright `e2e/mfa.spec.ts` (mocked, route-gate server) and `e2e-integration/mfa.spec.ts`
- `/organization-onboarding` authenticated workspace setup flow (workspace, domain allowlist, access defaults, invites)
- `/onboarding` compatibility redirect to `/organization-onboarding`
- `/forbidden` unauthorized route destination
- `/403` alias route for forbidden destination
- Protected product pages inside the shared shell:
  - `/insights` (was `/dashboard`)
  - `/documents`
  - `/graph`
  - `/graph/entities/[entityId]`
  - `/chat`
    - module map (`src/components/chat/`): `ChatPage.tsx` is the route shell (and re-exports `toTurnResponseFromHistoryMessage`); `ChatHeader`, `ChatThread` > `ChatTurnItem` (+ `ChatQuestion`, `AnswerNotices`, `NotFoundAnswer`, `ChatCitationChips`, `ChatTurnActions`), `ChatSuggestions` (new chat only) and `StreamingMessage` (in-progress turn), `ChatComposerPane` > `ChatComposer` (+ `ChatComposerCommands` settings popover), `EvidenceAside` (`CitationDetails`, `KnowledgeHub`, `AgentRunTimeline`, `RetrievalDebug`), `ScopeControls` (+ `ScopeConnectorSection`), `TrustPanelModal`, `DeleteSessionModal` and `ChatFeedbackModals`
    - hooks (`chat/hooks/`): `useChatSession` (sessions query, selection, `?session_id` URL sync, history, mutations), `useChatSettings` (persisted per organisation and user), `useChatScope` + `useChatSourceQueries` + `useContextModal`, `useChatStream` (one interface over `useChatWebSocket` or the HTTP mutation, chosen by `NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED`), `useChatSubmit`, `useChatFeedback`, `useChatOverlays`, `useCitationPanel`, `useCitationLinks` (number and source marked together, passage loaded ahead), `useAgentRunTimeline`
    - pure helpers: `chat-types.ts`, `chat-format.ts`, `chat-citations.ts`, `chat-sentence-links.ts` (numbers behind verified statements), `chat-turns.ts`, `chat-connectors.ts`, `chat-session-utils.ts`
    - `AnswerTrustPanel` keeps its props and composes the sections in `chat/trust-panel/` (confidence, sources, retrieval diagnostics, model, GraphRAG, policy, conflicts, verification, planner/critic, tool orchestration); the answer-explanation dialog loads it with `React.lazy` and a `Suspense` fallback
    - streaming render (R05-11): `generation.delta` text goes into a ref-backed store (`src/lib/chat/streaming-text-store.ts`) that notifies at most once per animation frame (16 ms timer without `requestAnimationFrame`); `StreamingMessage` is its only subscriber (`useSyncExternalStore`), so a token re-renders nothing else. `generation.replace` replaces all streamed text, `generation.final` sets the authoritative text; until then the text is provisional (`data-stream-state="provisional"`, no citation markers) and `chat.completed` still produces the finished turn. `useChatWebSocket().partialAnswer` is a live getter over the store
    - `ChatTurnItem` is `React.memo` with primitive props and one stable handlers object (`useChatTurnHandlers`); threads with more than `NEXT_PUBLIC_CHAT_VIRTUALIZE_MIN_TURNS` turns (default `50`) are virtualised with `@tanstack/react-virtual` (`ChatTurnRows`, rows measured with `measureElement`)
    - history loads newest page first (`GET /chat/sessions/{id}/messages?order=desc`, `NEXT_PUBLIC_CHAT_HISTORY_PAGE_SIZE` messages, default `100`, max `500`); scrolling to the top (or "Load earlier messages") loads the next older page by cursor and keeps the scroll position (`chat-history.ts`, `useChatHistoryPages`, `useThreadScroll`). The view follows new content only while the user is at the bottom, and never smooth-scrolls per token
    - reconnect (R05-13): after an unexpected close during a run, `ChatWSClient` reconnects with exponential backoff and full jitter (500 ms base, 15 s cap, 8 attempts; `reconnect` option), a fresh ticket per attempt, and sends `chat.resume` with the `message_id` and last `stream_sequence`; the hook discards events whose `(message_id, stream_sequence)` it already applied and any second terminal event. Close codes `4401`, `4403`, `4503` and `1008` are not retried. The composer shows "Reconnecting..." meanwhile; `resume_unavailable`, `provider_busy` and `connection_lost` have translated messages (`chat-ws-errors.ts`)
    - `useChatSettings` stores under `rudix.chat.settings.v1:<organizationId>:<userId>` from the auth session; the old global `rudix.chat.settings.v1` key is never read and is deleted on first read (it may belong to another user of the browser)
  - `/evaluations` question sets, checks, pass marks, schedules and A/B tests (see [Evaluations](#evaluations))
  - `/automations` results and own automations, `/admin/ai/automations` for admins (see [Automations](#automations))
  - `/reports` with one period for all reports and only the reports a role may open
  - `/rag-pipeline` Pipeline Explorer
  - `/connectors`: connected sources, read only, for everyone who may see documents
  - `/user/profile`: account, preferences, notifications and linked accounts of connected sources
  - `/settings`: redirect to the profile or the admin page that took the tab over
  - `/admin`: admin console with eight groups; the full list with access rules is
    `docs/roadmap/V1_6_0_UI_INVENTORY.md`, old addresses are in `config/route-redirects.mjs`
  - people, security, developer, source and AI pages of the admin console share the parts in
    `src/components/admin/kit/`: page frame, table with a menu per row (a list on phones), form
    drawer, one-time secret dialog. Destructive actions ask first; what cannot be undone needs a
    typed name. Limits of agent runs are in the Budgets tab of `/admin/ai/agents`, external MCP
    servers in its MCP tab
  - `/admin/ai/bots` (owner/admin roles only, 0.9.0 R09-04): Slack and Teams bot administration - Connect Slack (follows only an `https://slack.com` authorize URL), Teams install form with a write-only credential, a list of bots, and per bot its channels (each saved on its own), what the bot accepts, connected people (chosen with the person picker), usage for 7/30/90 days, and disconnect; loading, empty, error, forbidden and rate-limit (retry-after) states (`src/lib/api/bots.ts`, `src/components/admin/bots/`)
  - `/admin/organization/email` (owner/admin roles only, 0.9.0 R09-05): provider status and last-24h counts (no secret values), test send (own address only in production), delivery log with status/type/recipient/date filters and pagination, and template preview with sample data in a chosen language in a fully sandboxed `srcDoc` iframe (`src/lib/api/admin-email.ts`, `src/components/admin/email/`)
  - `/protect/*` (needs `ai_security:view`; 1.9.0): AI Protect, see [AI Protect](#ai-protect-r19-10-190)
  - Notification center preferences (0.9.0, R09-06): per-category email preferences from `GET/PUT /admin/email/preferences/me`; mandatory categories (invitations, security alerts, account emails) are locked with an explanation
  - `/admin/sources/connectors` catalogue (0.9.0, R09-06): the providers the API returns; registered keys get their brand presentation and an unknown key a generic card; no placeholder or "coming soon" entries
  - `/admin/organization/features` (owner/admin roles only): every feature with a plain description, search, and a switch that asks for confirmation and an optional reason; features the server reserves for the operator are shown without a switch
  - `/admin/system/troubleshooting` (`security_center:view`): one file for support about an answer, document, source update, quality test or failed job; private content is left out by default
  - `/admin/system/search-index` (owner/admin roles only): read-only vector index status - active embedding model, a running rebuild's progress for your organisation (polls only while building), legacy-mode notice; data from `GET /admin/vector-index/status` (`src/lib/api/vector-index.ts`)
  - `/admin/ai/models?tab=keys` (owner only, R11-11): the organization's own OpenAI, Anthropic, and Gemini keys, one row per provider (label, `••••last4`, status, last checked, last used) with add, replace, check, and remove, plus the "Use only our own keys" switch. The key field is write-only: masked, never pre-filled, cleared after every attempt, and never sent to error reporting (`api_key` is redacted by `src/lib/observability/redaction.ts`). Setting, rotating, and removing a key re-authenticate first: the MFA step-up (`useStepUp`) when it applies, otherwise a password check (`POST /auth/reauthenticate`, token sent as `X-Rudix-Reauth`, `components/admin/model-keys/useReauth.tsx`). Non-owners get the forbidden state and no card on `/admin`; `404` shows that organization keys are not enabled. Data from `/model-credentials` (`src/lib/api/model-credentials.ts`, Zod contract in `src/lib/schemas/model-credentials.ts`). `/admin/model-provider` and `/admin/model-profiles` suggest `openai`, `anthropic`, and `gemini` and show owners which key (organization or platform) a provider will use. 1.2.0 (R12-03) adds a fourth card, "Rerank API" (provider `rerank`), for the hosted endpoint of the dedicated reranker, and the "Source ranking" task on `/admin/model-profiles`, which suggests the adapters `llm_listwise`, `api`, and `local`.

### Shared Shell and Protection

- Reusable authenticated shell with:
  - responsive sidebar and mobile drawer navigation
  - top bar with route context, notifications, help, and profile menus
  - content container shared by all product pages
- Route metadata and role-aware navigation actions for all product routes.
  - the session keeps any of the eight organization roles the backend returns
    (owner, admin, member, viewer, reviewer, developer, security_admin, billing_admin);
    unknown roles fall back to `NEXT_PUBLIC_AUTH_DEFAULT_ROLE`
  - `src/lib/navigation/definition.ts` is the one description of all pages (sidebars, section
    tabs, command palette, breadcrumbs, route guard); its roles mirror the backend permissions.
    security_admin and billing_admin reach their profile and their pages of the admin console
  - entries a person may not open are hidden, not disabled
  - the shell is `components/layout/AppShell.tsx` with its parts in `layout/shell/`: user
    sidebar (connected sources under Connectors, recent chats), admin sidebar, top bar
  - the first steps are offered as "Getting started" in the sidebar and never open by themselves
- Protected-route behavior:
  - unauthenticated users are redirected to `/login?next=...`
  - unauthorized users are redirected to `/forbidden`
- Forbidden state behavior:
  - reusable `ForbiddenState` component for inline and full-page authorization failures
  - includes optional support action via environment configuration
  - displays safe trace/request ID values when available from backend responses
- Top bar behavior:
  - profile menu shows safe user and organization context with profile and sign-out actions
  - help menu links to configured docs/support/shortcuts/README resources
  - notifications menu consumes optional backend feed and shows loading, empty, and unavailable states
  - global search command menu (`Cmd/Ctrl + K`) provides:
    - page navigation from the navigation definition, with synonyms, limited to what the person may open
    - document search by filename/status from organization-scoped document list data
    - recent chat session shortcuts
    - permission-aware route filtering and helpful empty states
  - menu actions are permission-aware
- Login behavior:
  - validates credentials using React Hook Form + Zod
  - redirects already authenticated users away from `/login`
  - redirects successful sign-in to requested protected route (`next`) or the start page of the preferences (`/chat`)
  - supports environment-driven SSO and forgot-password links when configured
- Account access behavior:
  - there is no self-registration; workspace administrators invite users (team invitations, SCIM, or SSO)
  - `/signup` redirects to `/login` so old links keep working
  - the login page shows a "ask your workspace administrator to invite you" hint instead of a create-account link
  - public CTAs (hero, plan cards, final CTA bands) lead to the demo/contact form, never to signup
- Organization onboarding behavior:
  - requires authenticated session and redirects unauthenticated users to `/login?next=/organization-onboarding`
  - redirects already-onboarded sessions to `/chat`
  - validates workspace name, optional domain allowlist, default access settings, and invite emails/roles
  - supports draft save/resume through backend endpoints when configured, with local fallback
  - completes onboarding by creating/updating organization context and routing to `/chat`
- Documents page behavior:
  - "Upload document" button and drop anywhere on the page for `pdf`, `txt`, and `docx` files, only for roles that may upload; an empty library shows one large upload area instead of filters and table
  - document table (name with collections and tags, status, source, updated); freshness and quality appear in the status column only when they are a problem; search and status in sight, type, freshness, quality and sort behind "Filters"
  - row menu for inspect, details, download, collections, re-index and delete with role-based enablement; "Re-index all" in the page menu asks for confirmation
  - polling while documents are in transitional states (`uploaded`, `processing`, `deleting`)
  - inspect drawer with facts (type, pages, chunks, dates, checksum) and chunk previews, with loading/empty/error states
- Overview for everyone (`/insights`, `components/dashboard/`):
  - the user's own questions and chats, the documents they can open, documents that need work, recent chats, and latest documents
  - "Upload document" only for users who may upload; a payment notice only when a payment is overdue
  - each block loads on its own: a failed request shows its own retry and never empties the page
- Admin overview (`/admin`, `components/admin/overview/`):
  - "Needs attention" first (incidents, failed jobs, limits, payments, sources, approvals, access conflicts, feedback); checks the role may not read are left out, and "nothing needs your attention" is shown only when every check answered
  - five figures with the change against the previous period, four charts, open questions, then task links; one period (`?period=7d|30d|90d`) for all of it, passed on to the pages behind the figures
  - figures without data say "No data yet"; charts are hidden for a new organization
- Reports area behavior:
  - `ReportsShell` holds the heading, the period (`?period=7d|30d|90d`) and the tabs; the sections are
    Overview, Answer quality, Sources, Usage, Access, Feedback and Knowledge gaps
  - `src/lib/reports.ts` offers a report only to the roles its endpoints accept: owners and admins see
    all, reviewers see Answer quality and Feedback, members and viewers a link to their own `/insights`
  - each report loads only the data it shows (`report-queries.ts`) and links to the admin page where the
    work is done; a failed part shows its own retry and never a zero
  - Answer quality filters by confidence and problem on the backend and opens an answer with its
    permission-safe sources in a drawer
- Product analytics behavior:
  - privacy-aware consent-gated tracking for activation and feature usage
  - optional Matomo script loading when `NEXT_PUBLIC_ANALYTICS_ENABLED=true` and Matomo env vars are configured
  - admin-safe summary cards for activation funnel and feature usage without raw document text or prompt data
- Chat page behavior:
  - supports one-shot RAG mode and explicit agentic mode toggle for plan-act-observe execution
  - agentic mode calls `/agent/runs` with typed payloads and renders final cited answer in-thread
  - context panel includes safe agent timeline (status, budgets, stop reason, and step durations)
  - step-level raw payloads are intentionally hidden from UI to avoid sensitive data exposure
  - answer language selector supports `en`, `de`, `es`, `fr`, plus auto and match-question modes
  - contextual help links surface multilingual guidance from the chat composer, profile language setting, and document language/OCR sections
- Former settings page (the sections now live on `/user/profile`, `/admin/organization`, `/admin/security/policy`, `/admin/organization/billing`, `/admin/organization/defaults` and `/admin/sources/processing`):
  - Profile tab: display name and email from `/me`, personal preferences from `/me/preferences`, sign-out-all-devices, and account deletion; each action shows an unavailable state when its endpoint is not configured
  - Profile language setting updates the browser locale and links to multilingual help content
  - Organization tab: org profile and workspace defaults from `/organization` and `/organization/settings`, ingestion config from `/organization/ingestion`, team member management from `/team/members*`, chunking profile catalog (admin-only, preview stats without raw chunk text), and danger-zone actions when endpoint URLs are configured
  - Security tab: active sessions from `/security/sessions` with per-session revoke actions; login policy from `/security/login-policy` (owner/admin); security posture from `/security/posture`; audit events are on `/admin/security/audit-log`, roles on `/admin/people/roles`
  - Billing page: plans, plan info, limits, usage, invoices, and billing contact from `/billing/*`; without a payment provider the amounts the server works out from usage are shown as an estimate, not as invoices; portal redirect for card/subscription management; restricted to billing admins and owners
  - each section renders a clear unavailable state when its backend endpoint URL is not configured or returns `501` - tabs remain navigable while backend stubs are in place
  - local fallback for preferences only: when `NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK=true`, personal preferences persist to `localStorage` under key `rudix.settings.preferences.v1` when the remote endpoint is absent or fails; no tokens, session data, or backend-derived private content are stored locally
  - role-based access: all roles can view and edit their own Profile; Organization workspace defaults and team management require admin or owner; Security login policy and audit events require owner or admin; Billing requires billing_admin or owner permissions (`billing:view` / `billing:manage`); danger-zone actions (transfer, archive, delete org) require owner
  - sensitive-value redaction: access tokens are never rendered; refresh sessions are backend-managed via HttpOnly cookies and are shown only as a cookie/status indicator; billing card numbers and CVVs are never displayed; raw chunk text, raw prompts, and retrieved document content are never shown in settings views; backend error strings are not rendered verbatim
- Document detail behavior:
  - facts under the title, "Ask in Chat" as the primary action, download next to it, everything else in the actions menu; delete asks in a dialog
  - tabs: overview with lifecycle timeline, chunks, quality, metadata, versions, related documents, errors
  - overview panel shows safe chunk diagnostics including applied strategy, OCR flag, language, token distribution, reason codes, and profile-aware re-index controls
  - chunk preview search matches preview text plus safe metadata (`section_path`, page, language, offsets) and keeps full chunk text permission-gated
  - document language and OCR panels expose admin overrides plus multilingual help links for troubleshooting
  - "Related documents" tab (1.4.0, R14-09): related documents from `GET /documents/{id}/relations` grouped by reason (supersedes, newer version, references, similar content, ...) with evidence and paging, and a graph view from `.../relations/graph` (depth 1 or 2) with a text list of the same relations; loading, empty, forbidden (`403`, needs `graph:view`), unavailable (`503`, graph off) and error states
  - the chat trust panel shows "Related sources" (1.4.0, R14-09) when the related-document expansion ran: added documents with the relation reason, passages added, superseded sources
- Admin page behavior:
  - usage summary cards for events, tokens, cost, confidence, and latency
  - usage trend table sourced from `/admin/usage` with date-range filters
  - audit explorer sourced from `/admin/audit-logs` with actor/action/entity/organization/document/collection/IP/session/result/severity filters
  - authenticated export from `/admin/audit-logs/export` in CSV and JSON formats with sanitized metadata only
  - workspace portability page at `/admin/security/data` for requesting sanitized export jobs, validating import artifacts before processing, downloading artifacts, and reviewing job warnings/errors
  - owner/admin-only access with forbidden-state fallback when authorization changes
  - full organization export and import (1.7.0, R17-10), same page, no new route: owners with `organization_data:export` see "Full organization export" only while the `organization_full_export` flag is on (options, passphrase with confirmation and a no-recovery warning, "what is not included" list, password re-authentication through the shared `useReauth` dialog, progress by stage, download with expiry, cancel); owners with `organization_data:import` see the import wizard only when the backend import API is enabled (`ORG_IMPORT_API_ENABLED`; the client probes it, a bare 404 means disabled): resumable chunked upload (chunk size from the server, resume on `upload_offset_mismatch`, SHA-256 computed slice by slice in `src/lib/crypto/sha256.ts`), validation with passphrase, owner validation report, apply (passphrase, optional member mapping JSON, existing accounts to add, set-password emails), result and a post-import checklist (API keys, connectors, model keys, domains, SSO). Passphrases live only in form state, are never sent twice, and are cleared after submit. Code: `src/components/admin/portability/*`, `src/lib/api/org-portability.ts`, `src/lib/api/org-import-upload.ts`, `src/lib/schemas/org-portability.ts`. Downloads are read into memory as a blob, so very large archives are better fetched with the operator CLI.
  - quick links to documents, chat, evaluations, and pipeline explorer
  - "Cost per stage" section on `/admin/insights/usage` (0.9.0, R09-09): `StageCostSection` reads `GET /admin/usage/stage-costs` for the selected window (at most 90 days) and shows total cost, cost per question, a lazy bar chart of cost per ledger stage, a stage table (tokens, cost, estimated badge), and cost per question by plan, with loading, empty, error, forbidden, and 429 states
  - plan stage limits on `/admin/organization/limits` (0.9.0, R09-09): `StageLimitsEditor` saves `stage_limits` through `PATCH /admin/quotas/policy`; "Allow every stage" sends `null`, otherwise one toggle per optional stage; read-only for roles that cannot edit
  - `/admin/organization/features` lists every flag the server returns (0.9.0, R09-08), with a translated label or the flag name, and an "Experimental" tag for `chat_tool_orchestration` (`EXPERIMENTAL_FLAGS` in `src/lib/api/feature-flags.ts`)
- Admin security center behavior:
  - consolidated security posture summary for auth/session status, role visibility, domain restrictions, retention posture, and audit health
  - deep links for audit logs, team settings, retention controls, billing/plan controls, and optional API key/webhook controls when configured
  - unresolved warning and recommendation panels with safe operational language (no compliance over-claims)
  - owner/admin-only access with forbidden-state fallback when authorization changes
- Admin governance page behavior:
  - organization-scoped policy controls for agentic mode, MCP exposure, tool allowlists, and runtime budgets
  - external MCP server policy form with side-effect warning acknowledgment flow
  - MCP endpoint status panel showing configured transport, auth, and rate-limit posture
  - typed API client integration with `/admin/governance` and explicit loading/empty/error/forbidden states
- Pipeline Explorer remains fully functional within the shared shell:
  - starts from a document or one of the person's recent questions
  - list of steps with status and duration, refreshed while running
  - details of a step in a drawer
  - loading/error and permission-aware states
- Public marketing foundation:
  - reusable marketing header, mobile navigation, footer, and CTA components
  - header keeps four items (Product, Solutions, Security, Pricing) plus Login and Request Demo, and marks the current section with `aria-current="page"` (sub-pages such as `/solutions/hr` highlight Solutions)
  - footer groups Product, Solutions, and Company & Support, plus a legal row linking every `/legal/*` page; signed-in app links stay out of the footer
  - centralized public link resolution with environment-driven overrides
  - shared public SEO metadata helper (title, description, canonical, hreflang, Open Graph, social cards)
  - SEO titles in `public.seo.*` are stored without the brand; the root layout template appends ` | Rudix` to `<title>`, and the helper adds it once to Open Graph/Twitter titles
  - locale-aware public metadata for `en`, `de`, `es`, `fr`, `ar`, and `fa`
  - sitemap and robots generation for localized public routes
  - skip-to-content link and semantic landmarks for accessibility
  - typed public changelog source data in `src/lib/public-site/changelog.ts`
  - release notes should be curated from release tags and milestones, then stripped of private issue details before publication
- Public site redesign (minimal modern):
  - design source: Stitch project "Rudix Public Site Redesign"
  - shared `site-*` color tokens in `src/app/globals.css` (`.rudix-public`), used as Tailwind classes such as `bg-site-surface` and `text-site-ink-muted`
  - `PublicMarketingLayout` takes `theme="light" | "system"`; `system` follows the OS dark preference. All public marketing, solution, contact, status, changelog, and legal routes use `system`; auth pages (login, signup, accept-invite, SSO callback, organization onboarding, forbidden) set `.rudix-public` with `data-public-theme="system"` on their own root
  - shared building blocks live in `src/components/public/site/*`: `primitives` (tokens-aware icon, section, heading, buttons), `SiteBlocks` (breadcrumb, split hero, icon cards, source chips, query list, step grid, CTA panel), `SiteMocks` (illustrative chat and source mocks), and the crawlable `<details>` `SiteFaq`
  - page sections live in `src/components/public/{landing,product,pricing,security}/*`; solution pages compose the shared blocks with their existing `public.<solution>.*` messages
  - legal pages share `LegalPageLayout` (sticky table of contents, review notice)
  - copy lives in `public.*` messages for every locale; product mocks are built from UI rather than screenshots and must never show invented metrics, statistics, or certification claims

### Persian and Arabic font (Pelak)

- Persian (`fa`) and Arabic (`ar`) use **Pelak** (Fontiran) as the primary typeface, with the bundled Vazirmatn as fallback (`src/app/globals.css`).
- Pelak is a commercial font. Its files are **not committed** (the repository is public); `public/fonts/pelak/*` is git-ignored except `.gitkeep`.
- To enable it, place the licensed TTF files in `public/fonts/pelak/` with these names: `Pelak-Thin.ttf`, `Pelak-light.ttf`, `Pelak-Regular.ttf`, `Pelak-Medium.ttf`, `Pelak-SemiBold.ttf`, `Pelak-Bold.ttf`, `Pelak-ExtraBold.ttf`, `Pelak-Black.ttf`. The Docker build copies `public/` as-is, so CI/CD must provide the files from a private source (for example a secret artifact or private bucket) before `docker build`.
- Serving Pelak on a website requires a Fontiran web license. Without the files, `fa`/`ar` pages fall back to Vazirmatn automatically.
- `src/proxy.ts` excludes `/fonts/` from locale routing so font requests are not redirected.

### Localized public SEO conventions

- Use `buildLocalizedPublicMetadata()` for public pages so canonical URLs, Open Graph locale tags, and hreflang alternates stay aligned.
- Add new public pages to `src/lib/public-site/sitemap.ts` so they are emitted for every supported locale.
- Keep localized SEO copy in `src/i18n/messages/*.json` under `public.seo`.
- Prefer locale-prefixed public URLs in metadata and sitemap output, with `x-default` reserved for the default locale.
- When adding new public routes, check the layout for long German and French copy before shipping.

### Right-to-left locale conventions

- Locale direction is resolved by `src/i18n/direction.ts` and applied to the root
  `<html>` element. Add a locale to `SUPPORTED_LOCALES` only after its complete message
  catalog is present. Arabic and Persian are available through
  `src/i18n/messages/ar.json` and `src/i18n/messages/fa.json`; RTL detection also
  supports Hebrew, Urdu, and
  related RTL language tags, including region variants such as `ar-SA` and `fa-IR`.
- Prefer Tailwind logical utilities (`ms`/`me`, `ps`/`pe`, `start`/`end`,
  `border-s`/`border-e`, and `text-start`/`text-end`) for layout. Avoid physical
  left/right utilities unless the content is intrinsically directional.
- Add `rtl-mirror` only to semantic direction controls such as back/forward arrows and
  chevrons. Do not mirror logos, status icons, media controls, or neutral symbols.
- Wrap user-generated titles, source names, citations, and messages with `BidiText` (or
  use `dir="auto"`). Wrap URLs, emails, code, file paths, API keys, IDs, dates, and
  technical numbers with `TechnicalText`; code elements are LTR by default.
- Test every new shared component under both `<div dir="ltr">` and `<div dir="rtl">`.
  Keyboard order must follow DOM order; do not reverse DOM order solely for appearance.
  Add Playwright screenshots for public navigation, the app shell, chat, reports, and
  any new drawer or modal in both directions.

### Rendering and locales (R07-01, R07-02)

- There are two root layouts and no `src/app/layout.tsx`. Both render
  `src/components/layout/RootDocument.tsx` (`<html lang dir>`, fonts, the single
  `NextIntlClientProvider`, query, and consent providers) and export `ROOT_METADATA`
  (`src/lib/root-metadata.ts`).
  - `src/app/[locale]/layout.tsx` (public site): `generateStaticParams()` returns the six
    `SUPPORTED_LOCALES` and `dynamicParams = false`, so every public page is prerendered
    once per locale at `next build` and served from the cache
    (`Cache-Control: s-maxage=31536000`). It ships only `PUBLIC_NAMESPACES`.
  - `src/app/(app)/layout.tsx` (signed-in app): the locale stays in the `NEXT_LOCALE`
    cookie (`src/i18n/request.ts`), pages render per request, and it ships
    `APP_NAMESPACES`.
  - Navigating between the two groups (for example from `/en/login` to `/chat`) is a
    full page load, not a client-side transition.
  - Unmatched URLs render `src/app/global-not-found.tsx` (`experimental.globalNotFound`
    in `next.config.ts`) with `NotFoundPage`, status 404 and `noindex`, in the URL-prefix
    or cookie locale. `[locale]/not-found.tsx` and `(app)/not-found.tsx` handle
    `notFound()` inside each group; `[locale]/error.tsx` and `(app)/error.tsx` re-export
    `src/components/errors/RouteErrorFallback.tsx`.
- Rule: every server page and layout under `src/app/[locale]` calls
  `useRequestLocale(params)` (or `await setRequestLocaleFromParams(params)` in an async
  page) from `src/i18n/request-locale.ts` before any next-intl server API, and nothing
  under `[locale]` reads `cookies()` or `headers()`. Client pages (login, accept-invite,
  SSO callback, onboarding, organization onboarding) are covered by the layout.
- Dynamic exceptions: `/[locale]/status` (`force-dynamic`, live data), `/[locale]/forbidden`
  and `/[locale]/403` (read `searchParams`).
- Public pages are rendered at build time, so their `NEXT_PUBLIC_*` values (and the
  startup-check banner) come from the build environment; signed-in routes still check the
  runtime environment on each request.
- Message namespaces (`src/i18n/namespaces.ts`): nested providers do not merge messages,
  so each root layout passes `pickMessages(messages, namespaces)` from
  `src/i18n/messages.ts`.
  - `PUBLIC_NAMESPACES`: `auth`, `cookieConsent`, `errors`, `languageSwitcher`, `public`
    (every namespace used by files reachable from `app/[locale]` pages and
    `RootDocument`).
  - `APP_NAMESPACES`: every namespace, including `public`, because
    `(app)/not-found.tsx` renders `NotFoundPage` inside the public layout.
  - A package that adds a top-level namespace adds it to `PUBLIC_NAMESPACES`,
    `APP_NAMESPACES`, or both in the same commit; `src/i18n/namespaces.test.ts` fails
    otherwise, and `src/i18n/public-namespaces.test.tsx` renders every public page with
    only the public namespaces and fails on a missing message.
- Checks: `node scripts/check-prerendered-routes.mjs` (CI step "Check prerendered public
  routes", after `next build`) requires every path in `config/static-public-routes.json`
  (the sitemap minus `/status`, kept equal by
  `src/lib/public-site/static-public-routes.test.ts`) for all six locales in
  `.next/prerender-manifest.json`. `e2e/public-static-parity.spec.ts` compares title,
  description, robots, canonical, hreflang, Open Graph, Twitter, JSON-LD,
  `<html lang dir>` and hashes of the `<main>` text and structure against
  `e2e/fixtures/public-parity-baseline.json`, recorded before this change and never
  re-recorded in `0.7.0`, and fails on any `MISSING_MESSAGE` console message.
- Measured with a staging build (`NEXT_PUBLIC_DEPLOYMENT_ENV=staging`, staging API and
  app URLs) and `next start -p 3911`:

  | Measure                       | Before (develop `3b4705a1`)                               | After                 |
  | ----------------------------- | --------------------------------------------------------- | --------------------- |
  | Prerendered routes            | 4 (`/_global-error`, icon, robots, sitemap)               | 190, incl. 144 public |
  | `/en` HTML bytes              | 364,788 (327,323 when the server has no env)              | 148,177               |
  | `/en` HTML bytes, `gzip -9`   | 95,525                                                    | 39,212                |
  | `/de/product` HTML bytes      | 405,040 (359,061 without env)                             | 171,727               |
  | `/en/pricing` `Cache-Control` | `private, no-cache, no-store, max-age=0, must-revalidate` | `s-maxage=31536000`   |
  | `/en/pricing` hreflang `Link` | seven alternates                                          | unchanged             |

  Before, a server started without the `NEXT_PUBLIC_*` env rendered the startup-check
  banner on public pages; the 327,323 and 359,061 figures are that case.
  `robots.txt`, `llms.txt` and `icon.svg` are byte-identical; `sitemap.xml` is identical
  except `<lastmod>` (the build time).

### Token storage and route gate (R07-09)

- The access token is kept only in memory (`src/lib/auth/session-store.ts`, read through
  `useAuthSession`, which uses `useSyncExternalStore`). Nothing token-bearing is written to
  `localStorage`. A reload or a new tab calls the refresh endpoint with the HttpOnly refresh
  cookie (`credentials: "include"`) and is signed out on `401`. With
  `NEXT_PUBLIC_AUTH_PROVIDER=app` the refresh endpoint defaults to
  `<NEXT_PUBLIC_API_URL>/auth/token/refresh`, so `NEXT_PUBLIC_AUTH_REFRESH_URL` is needed only
  for another path or another provider (before this, a reload without it signed app users
  out). The app and API must be the same site for the `SameSite=Lax` refresh cookie to be sent.
- `src/lib/auth-session.ts` keeps its exported names: `readSessionFromStorage()` returns the
  in-memory session, `writeSessionToStorage()` writes memory, `clearSessionStorage()` clears
  memory and the legacy keys.
- Compatibility: a session stored by 0.6.x in `localStorage["rudix.session.v1"]` is loaded
  once into memory (`NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ`, default on) and removed after the
  first successful refresh or authenticated response, so signed-in users stay signed in across
  the deploy. It is kept in 1.0.0 and removed in 1.1.0 (docs/29 "Removed and kept in 1.0.0"):
  no release was deployed, so users have had no transition, and Playwright specs still seed
  that key.
- The dev-only local fallback (`NEXT_PUBLIC_AUTH_LOCAL_FALLBACK=true` or
  `NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN`) has no refresh cookie and keeps a tab-scoped copy
  in `sessionStorage["rudix.session.dev.v1"]`.
- Refreshes across tabs are serial: the token-free lease `rudix.auth.refresh.lock.v1` is held
  during each refresh, and a waiting tab runs its own refresh after the holder releases
  (never reusing a rotated refresh token). Sign-out still reaches other tabs through the
  auth-boundary storage event.
- The SSO callback page moves the token from the query into memory and replaces the URL.
- Route gate: with `RUDIX_ROUTE_GATE=enforce` (server env, default `off`), `src/proxy.ts`
  redirects an app-route request without the `RUDIX_SESSION_HINT_COOKIE_NAME` cookie
  (default `rudix_session_hint`, set by the backend when
  `APP_AUTH_SESSION_HINT_COOKIE_ENABLED=true`) with `307` to
  `/{locale}/login?next=...` before the shell renders. It never reads roles or claims; role
  checks stay in `ProtectedAppLayout` and the backend. Enable the backend hint for one
  refresh-token lifetime before enforcing the gate (docs/11 `## Authentication`).
- `AUTHENTICATED_APP_ROUTE_SEGMENTS` now includes `knowledge`; a test derives the segment list
  from `src/app/(app)` so new app routes cannot be missed. `robots.txt` now disallows
  `/knowledge`.
- E2E: the `chromium-route-gate` project runs `e2e/route-gate.spec.ts` against a third dev
  server (`PLAYWRIGHT_GATE_FRONTEND_PORT`, default 3103, dist dir `.next-e2e-gate`).

### Generated API client (R07-05)

`npm run api:check-handwritten` (`scripts/check-api-handwritten-types.mjs`, run in CI directly after `api:check`) scans `src/lib/api/*.ts` and fails on an exported type or interface whose name ends in `Response`, `Item`, `Record`, `Summary`, `Detail`, `Entry`, `Result`, `Payload` or `Request` unless its declaration references `Schemas[`, `components[` or `operations[` (directly or through a local alias of the schema).

The check is name-based. A response type with another name (for example `SecuritySession`, an alias of `SessionItem`) must still be derived from the schema; otherwise a backend rename does not fail `npm run typecheck`.

If an endpoint has no typed 2xx schema in the OpenAPI export, or the type is a client-only view model, add its name to `config/api-handwritten-allowlist.json` with a one-line reason. Keep the list as short as possible: give the backend route a Pydantic `response_model` instead whenever the frontend consumes the body. The agent trace, metadata filter-documents and revoke-all routes were typed this way in R07-05 (see `docs/07_API_DESIGN.md`).

See `## API type generation` for the regeneration workflow and the type helpers.

### Component size (R07-10 part 2)

Large components are split behaviour-preservingly: the original module path keeps
its exports, and the extracted pieces live in sibling folders (each file under 500
lines). Query keys moved into `queryKeys` in `src/lib/api/query.ts` (after
`// anchor: D`) and return the same arrays as the former literals.

Split in this part (every resulting file is under 500 lines; the original module
path keeps its exports):

- `components/connectors/ConnectorSetupPage.tsx` -> `components/connectors/setup/`
  (config helpers, `ConnectionSetup` with `SourcePicker` and `SettingField`, and the setup
  guides; sources without a guide of their own use `AppSetupGuide`).
- `components/admin/AdminPermissionsPage.tsx` -> `components/admin/permissions/`
  (role matrix, resource access, conflicts, conflict drawer, access debugger tabs).
- `components/settings/OrganizationSettingsTab.tsx` -> `components/settings/organization/`
  (profile, workspace defaults, ingestion defaults and danger-zone sections plus
  shared helpers).
- `components/settings/SecuritySettingsTab.tsx` -> `components/settings/security/`
  (one component per card plus shared helpers).
- `components/settings/BillingSettingsTab.tsx` -> `components/settings/billing/`
  (plans and payments, plan, limits, usage, invoices and contact sections).
- `components/admin/AdminFeatureFlagsPage.tsx` -> `components/admin/features/`
  (groups, row and confirmation dialog).
- `components/user/UserProfilePage.tsx` -> `components/user/profile/`
  (`useProfileForm` hook with one save bar, profile and answer fields, photo,
  password dialog and account section).
- `components/admin/AdminFeedbackReviewPage.tsx` -> `components/admin/feedback-review/`
  (controller hook, summary, filters, results, overlays, detail panel, convert modal).
- `components/admin/AdminTeamPage.tsx` -> `components/admin/team/`
  (controller hook, members and invitations sections, dialogs, role editor).
- `components/admin/AdminMCPPage.tsx` -> `components/admin/mcp/`
  (status card, capability and tag editors, trust controls, policy form, panels).
- `components/admin/AdminAuditLogsPage.tsx` -> `components/admin/audit-logs/`
  (controller hook, summary, filters, results table, event drawer).
- `components/admin/AdminServiceAccountsPage.tsx` -> `components/admin/service-accounts/`
  (account form, token form, tokens panel, cards, created-token banner).
- `components/admin/AdminAIResponsePolicyPage.tsx` -> `components/admin/ai-response-policy/`
  (policy form, preview panel, shared labels and helpers).

Where a page held one large component, the state and mutations moved into a
`useXxxController` hook and the JSX into view components that receive the
controller, so behaviour, markup, classes and message keys are unchanged.

Still over 500 lines in `src` after this part (62 files, excluding tests; owned by
other packages or not in scope for `0.7.0`):

- `components/admin/`: `AdminSecurityCenterPage`, `AdminSourceHealthPage`,
  `AdminQueryAnalyticsPage`, `AdminWebhooksPage`, `AdminStatusPage`,
  `AdminGovernancePage`, `AdminLandingPage`, `AdminMonitoringPage`, `AdminQuotasPage`,
  `AdminAccessDebuggerPage`, `AdminUsagePage`, `AdminPermissionsAccessPage`,
  `AdminFailedJobsPage`, `AdminSSOPage`, `AdminRolesPage`, `AdminPage`, `AdminSCIMPage`,
  `AdminSafetyEvalPage`, `AdminApiKeysPage`, `AdminUsageAdoptionPage`,
  `AdminModelProfilesPage`, `AdminModelProviderPage`, `AdminGraphObservabilityPage`,
  `AdminTaxonomyPage`, `AdminObservabilityPage`.
- `components/settings/`: `RagProfilesSection`, `ChunkingProfilesSection`,
  `PromptTemplatesSection`.
- `components/connectors/`: `ConnectorConnectionDetailPage`, `ConnectorsPage`.
- `components/documents/`: `DocumentDetailPage`, `DocumentsPage`,
  `DocumentsUploadModal`, `DocumentMetadataPanel`.
- Other components: `collections/CollectionsPage`, `workspace/AgentWorkspacePage`,
  `workspace/AgentTraceReplayPage`, `dashboard/DashboardPage`, `layout/AppShell`,
  `chat/DocumentPreviewModal`, `chat/SourceScopeSelector`, `pipeline/RagPipelinePage`,
  `graph/GraphExplorerPage`, `graph/GraphEntityDetailPage`.
- Non-component modules: `lib/api/request.ts`, `lib/api/documents.ts`,
  `lib/api/query.ts`, `lib/api/evaluations.ts`, `lib/public-site/solutions.ts`,
  `test/msw/fixtures.ts`, `app/[locale]/(public)/organization-onboarding/page.tsx`.

### Bundle budgets (R07-03)

CI fails when a route's first-load JavaScript grows past its budget.

- Measured: `node scripts/check-bundle-budgets.mjs` after `npm run build` sums the chunks
  listed per route in `.next/diagnostics/route-bundle-stats.json`, compressed with
  `gzip -9` (one chunk at a time, then summed). It prints route, raw KB, gzip KB, budget
  and group, writes `.next/bundle-report.json`, and exits 1 on an over-budget route, a
  route without a budget, or a missing stats file (so a Next.js upgrade cannot disable it
  silently). Unit tests: `scripts/bundle-budgets-lib.test.mjs`.
- Budgets: `config/bundle-budgets.json` (groups for auth pages, marketing and the app
  default, plus per-route entries for app routes above the default). Every figure is
  `ceil(measured x 1.05)` KB from a build on this commit. Update them only from a fresh
  build's output; never lower the headroom or raise a figure to make a failing check pass.
- Spec targets are goals, not gates: 150 KB marketing and 300 KB app routes. The measured
  gap after this change: marketing 228.1 KB at most (78 KB above), app routes 308.7 KB
  for the ordinary ones (9 KB above) and 344.1 KB for `/chat` (the largest).
- Lazy modules (same module path and export name; the module is a `next/dynamic`
  wrapper over a `*Content.tsx` or `*Charts.tsx` sibling): `DocumentPreviewModal`,
  `TrustPanelModal`, the recharts blocks of the seven report and admin dashboards, and the
  Organization, Security and Billing settings tabs.
- `React.lazy` modules (no `next/dynamic` loader on these routes): the Web Vitals collector
  (`WebVitalsReporter`, mounted only with the flag and analytics consent), and on
  `/documents` (`list/DocumentsPageDialogs.tsx`, `list/DocumentsVirtualRowsLazy.tsx`) the
  upload, delete and assign-collections dialogs (loaded on first open, then kept mounted, with
  a skeleton card while loading) and the virtualised table body (above the row threshold;
  until it loads, the first 20 rows render with a spacer row of the estimated remaining
  height, so the scroll height does not jump). Tests that open these import the modules in
  `beforeAll` and wait with `findBy*`. `/documents`: 339.9 to 315.2 KB gzip.
- First-load JS (gzip KB) on this commit before and after, routes that changed by more than
  0.8 KB (the other 93 routes moved by 0.4 KB or less; marketing pages stay at 223-227):

  | Route                         | Before | After | Change |
  | ----------------------------- | ------ | ----- | ------ |
  | `/reports`, `/reports/[...]`  | 419.5  | 305.8 | -113.7 |
  | `/admin/source-health`        | 398.7  | 296.8 | -101.9 |
  | `/admin/permissions-access`   | 397.5  | 295.4 | -102.1 |
  | `/admin/usage-adoption`       | 396.5  | 294.3 | -102.2 |
  | `/rag-pipeline`               | 349.1  | 295.1 | -54.0  |
  | `/settings`                   | 339.8  | 311.7 | -28.1  |
  | `/admin/verified-answers`     | 299.3  | 294.6 | -4.7   |
  | `/knowledge`                  | 297.7  | 293.6 | -4.1   |
  | `/documents/[documentId]`     | 314.7  | 311.1 | -3.6   |
  | `/chat/answer-shared/[token]` | 295.9  | 292.7 | -3.2   |
  | `/chat/shared/[token]`        | 295.7  | 293.1 | -2.6   |
  | `/chat`                       | 342.9  | 344.1 | +1.2   |

  `/chat` grew by the `next/dynamic` loader: its trust panel and citation preview now load
  on first open, but the answer panel inside the old modal was already a lazy import.

- `experimental.optimizePackageImports`: nothing added. `lucide-react` and `recharts` are
  already optimised by default; a build with `zod`, `@tanstack/react-query`,
  `react-hook-form`, `next-intl`, `clsx` and `tailwind-merge` added
  produced identical sizes on every route.
- Removed unused dependencies `zustand`, `motion`, `@tanstack/react-table` and
  `class-variance-authority` (no imports in `src`) and five unreferenced default SVGs from
  `public/`. `eslint-config-next` already equals `next` (16.4.6).

### Pagination and large lists (R07-06, R07-10)

No list silently stops at one page: each shows a count ("Showing 20 of 45") or a
"Load more" button, and pickers search on the server.

- `src/lib/pagination/useInfiniteList.ts` wraps `useInfiniteQuery` for list endpoints.
  The next page comes from `next_cursor` when the response has one (once a list is
  cursor-paged, a missing cursor ends it); otherwise from `offset + limit < total`.
  It returns the flattened `items`, the first reported `total`, `hasMore`,
  `isLoadingMore` and `loadMore`. `useDebouncedValue` (300 ms) debounces search input.
- `src/components/pagination/LoadMoreFooter.tsx` renders the count, the button and a
  polite live region ("Loading more…"); `PickerSearchInput.tsx` is the search box of
  server-searched pickers. Strings live in `common.pagination` in all six catalogues.
- Documents table: `sort_by=created_at` (the default) loads keyset cursor pages with
  `include_total=true` on the first page and appends them with "Load more"; other sorts
  keep offset pages with page navigation. Above `NEXT_PUBLIC_TABLE_VIRTUALIZE_MIN_ROWS`
  rows (default 200) the body is virtualised with `@tanstack/react-virtual`, keeping
  real `<tr>` rows in document order with `aria-rowcount`/`aria-rowindex` and a sticky
  header. The list keeps its 4 s polling while documents are processing.
- Collection selectors (upload modal, assign dialog, chat scope menu and context modal,
  agent workspace) use `useCollectionSearchList` (server `search`, pages of 50).
  The collection policy member picker sends `search` to `GET /team/members`. Selections
  outside the loaded rows are kept.
- Collections page: offset pages of 20 with a count and "Load more"; collection
  documents in pages of 10. Membership diffs (document picker, chat collection scope)
  read every page through `fetchAllCollectionDocuments` instead of one 200-row request.
- Counts that used to scan 200 rows now read `total` of one-row pages: onboarding
  (documents and indexed documents) and the security center (members, admins, owners).
  The overview (`/insights`) reads only totals and no longer sums chunk counts.
- Chat citation preview loads the cited chunk with the `chunk_id` filter of
  `GET /documents/{document_id}/chunks`.
- R07-10 part 1: `DocumentDetailPage.tsx`, `DocumentsPage.tsx` and `CollectionsPage.tsx`
  are route shells over `components/documents/detail/`, `components/documents/list/`
  and sibling modules in `components/collections/` (state hooks, tables, panels,
  dialogs), every file under 500 lines, with the original exports kept
  (`AssignCollectionsDialog` is still exported from `CollectionsPage`). Their ad-hoc
  query keys moved into `queryKeys` after `// anchor: C` and return the same arrays.
- Remaining `limit: 200` in `src`: the recent checks behind "Last result" on
  `/evaluations` (one request for all rows) and the `collectionViews.allDocuments` cache key. The chat
  `NEXT_PUBLIC_CHAT_MAX_INDEXED_DOCS` request is a validation cache with its `total`, not
  a displayed list.

### Translation coverage (R07-12)

User-facing text in `src/components/chat`, `src/components/evaluations` and
`src/components/states` comes from `next-intl` messages in all six locales
(en, de, es, fr, ar, fa). ESLint enforces it: in those directories the
`no-restricted-syntax` rule is an error for literal JSX text and for literal
`aria-label`, `title`, `placeholder` and `alt` attributes (tests, `tests/`
folders and the files owned by other work packages are excluded: the
scope selector files, `DocumentPreviewModal*`, `TrustPanelModal*`). Icon-font
glyph names such as `open_in_new` (lowercase snake case) are not flagged. That
exemption also lets a lone lowercase word through (for example `run` or `of`),
so check those by hand in review; any other non-UI literal needs an
`eslint-disable-next-line` with a reason.

- Keys live in the existing namespaces: `chat.trustPanel.*`, `chat.feedback.*`,
  `chat.share.*`, `evaluations.<panel>.*` and the new
  top-level `states` namespace (also in `PUBLIC_NAMESPACES`, because
  `ForbiddenState` renders on the public `/forbidden` page).
- English values equal the previous literals, so existing tests assert the same
  text. Plurals use ICU (`{count, plural, one {...} other {...}}`); rich text
  uses tags (`<strong>`, `<code>`). `src/i18n/message-keys.test.ts` checks key
  parity; `src/i18n/message-placeholders.test.ts` checks that every translation
  keeps the English placeholders and tags.
- Pure helpers (`trust-badges.ts`, `trust-format.ts`, `trust-warnings.ts`,
  `agreementLevelLabel`) take a translator argument instead of returning
  English strings.
- Browsers: set `PLAYWRIGHT_EXTRA_BROWSERS=true` (CI does) to add Firefox and
  WebKit projects that run the smoke, public SEO and responsive specs. Install
  them once with `npx playwright install firefox webkit`.
  Some sandboxed macOS environments cannot launch Firefox or WebKit; CI is the
  reference for those two projects.

What remains untranslated: admin, connectors, settings and verified-answers
screens (deferred), public marketing and legal pages (owner decision), the scope
selector and document preview files (other packages), server-supplied text
(release-gate recommendations, backend error messages), and the percentage
placeholder `N/A` in `trust-format.ts` (`pct`, `score`). In the trust panel, preselecting a category in the
report dialog matches warning text against English keywords, so it only works
for English warnings.

Automated accessibility checks (`@axe-core/playwright`) are deferred: the
package is not approved as a dependency.

### Assets, error boundaries and Web Vitals (R07-04, R07-08, R07-11)

- **Icons and fonts are self-hosted.** Material Symbols Outlined is a subset served from
  `public/fonts/material-symbols/material-symbols-outlined.woff2` (21,436 bytes for 234
  names; the former stylesheet loaded the whole static font, 324,816 bytes, from Google).
  `@font-face` and `.material-symbols-outlined` live in `src/app/globals.css`; the page
  makes no request to `fonts.googleapis.com` or `fonts.gstatic.com` and the CSP allows
  neither.
  - `config/material-symbols.json` lists the names. `npm run icons:check` fails when `src`
    uses a name not listed. Names are found in `name=`/`icon=`/`icon:` props, in the text of
    elements with class `material-symbols-outlined`, and in `return "x"` inside helpers
    whose name contains `Icon` (such as `getFileIcon`); names that only appear in other maps
    are added to the list by hand (the script keeps existing entries).
  - To regenerate after adding a name: run `node scripts/material-symbols-subset.mjs`, then
    request `https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined&icon_names=<comma list>&display=block`
    with a browser User-Agent and save the `.woff2` it points to over the file above. Request
    **no axes**: the former stylesheet served the static default instance (FILL 0, weight
    400, grade 0, optical size 24), so `font-variation-settings: 'FILL' 1` has no visible
    effect and must keep having none; a variable subset would fill those icons and change
    shapes through optical sizing.
- **Brand mark.** `public/brand/rudix-mark.svg` is 303,577 bytes before and 16,093 after
  (embedded PNG resampled from 441x589 to 78x104; the largest rendered size is 32 px high on
  the SSO callback page, so 104 px covers it at 3x);
  `src/app/icon.svg` and `favicon.svg` went from 303,577 to 11,541 bytes (64x85). Paths,
  `width`, `height` and `viewBox` are unchanged. `next.config.ts` sets
  `images.formats` to AVIF and WebP.
- **Route error boundaries.** `src/components/errors/RouteErrorFallback.tsx` (translated,
  `errors.routeBoundary.*`) has a `page` variant (full screen, public routes) and a `segment`
  variant (inline card inside the app shell). `error.tsx` and `loading.tsx` exist for
  `chat`, `documents`, `collections`, `admin`, `settings` and `reports`, so an error in one
  page leaves the sidebar and header usable; `app/(app)/error.tsx` uses the segment variant
  too (it renders inside the shell), and `app/[locale]/error.tsx` the page variant.
  `src/app/global-error.tsx` replaces the root
  layout when that itself fails and uses `src/i18n/global-error-messages.ts` (all six
  locales, chosen from `<html lang>` or the `NEXT_LOCALE` cookie). `/admin/error-probe`
  throws on purpose when `NEXT_PUBLIC_E2E_ERROR_PROBE=true` (Playwright only; staging and
  production builds refuse the variable) and is a 404 otherwise.
- **Web Vitals (first-party, off by default).** With `NEXT_PUBLIC_WEB_VITALS_ENABLED=true`
  **and** analytics consent, `WebVitalsReporter` batches LCP, INP, CLS, FCP and TTFB (route
  patterns only) and posts them to `${NEXT_PUBLIC_API_URL}/telemetry/web-vitals`, which also
  needs `WEB_VITALS_INGEST_ENABLED=true` on the API. Nothing is sent otherwise.
- **Sentry** (0.7.0): the hand-rolled client uses the envelope endpoint
  (`/api/<project>/envelope/`) instead of the legacy store endpoint. Since 0.9.0 it is the
  `legacy` option and the official SDK is the default (see "Sentry SDK" below).
- Environment variables: `NEXT_PUBLIC_WEB_VITALS_ENABLED` (default `false`),
  `NEXT_PUBLIC_E2E_ERROR_PROBE` (test only; never set in staging or production).

### Realtime updates (R07-07)

- `RealtimeProvider` (`src/lib/realtime/`, mounted once by `AppShell`) reads
  `GET /events/stream` with `fetch` and the bearer header when
  `NEXT_PUBLIC_REALTIME_ENABLED=true` (default `false`). Events invalidate TanStack Query
  keys (`invalidation.ts`, merged within 250 ms); the page then refetches through the
  normal API. `useRealtime()` returns `disabled`, `connecting`, `connected` or
  `unavailable` from a module store, so it works outside the provider too. The stream
  client and invalidation map load on demand, so with the flag off no stream code is
  downloaded (first-load cost of the store and polling helper: about 1 KB gzip on
  `/documents`, measured against `develop`).
- Reconnects use full-jitter backoff (500 ms base, 30 s cap) with `Last-Event-ID`; a `401`
  refreshes the token once; `404`/`503` mark the stream unavailable and retry after five
  minutes; `429` backs off. A tab hidden for 60 s closes the stream and refetches every
  mapped key once when visible again.
- `useRealtimeAwareInterval(base, { covered })` (`polling.ts`) replaces every network
  polling interval: `false` in a hidden tab, `false` while connected, at least
  `NEXT_PUBLIC_REALTIME_FALLBACK_POLL_MS` (default 15000) while enabled but disconnected,
  and `base` with realtime off. Data no event describes (health checks, evaluation and
  safety-eval progress, vector index, portability jobs, sync item counts, agent step
  progress) passes `covered: false` and keeps `base` while visible. Every polling query
  sets `refetchIntervalInBackground: false`; `refetchOnWindowFocus` refreshes on return.
- The chat agent run timeline follows `GET /agent/runs/{run_id}/stream` while the run is
  not terminal (realtime flag on) and polls only when the stream is unavailable or ends.
- Tests: `src/lib/realtime/*.test.ts(x)` (parser, backoff, provider with an MSW streaming
  body: no list or status requests over 30 s while connected, a status event refetches
  within 2 s), `useAgentRunTimeline.sse.test.tsx`, and `e2e/realtime-fallback.spec.ts`
  (hidden tab stops polling).

### Request-time configuration and CDN (R08-11, R08-12)

- `NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE` is `build` (default) or `request`. Build mode is
  unchanged: every `NEXT_PUBLIC_*` value is inlined at `next build`, and the prerendered HTML
  and headers are what they were before.
- Request mode: the proxy (`src/proxy.ts`) serves `/runtime-config.js`, which sets
  `window.__RUDIX_RUNTIME_CONFIG__` (frozen) to the allowlisted names of the server's runtime
  environment, with `Cache-Control: no-store` and `nosniff`; the root document loads it with
  `next/script` `beforeInteractive`, so it runs before any app module and pages stay
  prerendered. In build mode the path answers 404. It is served by the proxy and not by an app
  route because a new top-level route segment would change the RSC payload of every
  prerendered page.
- Allowlist: `config/public-runtime-keys.mjs` (`PUBLIC_RUNTIME_KEYS`: URLs, deployment
  environment, feature flags, limits, Sentry, Matomo/GA ids, support and help links). Every
  other `NEXT_PUBLIC_*` name read in `src/` is listed in `BUILD_ONLY_PUBLIC_KEYS` with a reason:
  development-only flags and secrets (never allowlisted), the public-page links and
  `NEXT_PUBLIC_PUBLIC_SITE_URL` (prerendered), the `NEXT_PUBLIC_CONTACT_*` contact-form
  settings (the prerendered contact page renders them, so a served value would break
  hydration), `NEXT_PUBLIC_ASSET_PREFIX`, CSP inputs.
  `src/lib/public-env.test.ts` fails on a name in neither list.
- Code reads allowlisted names with
  `publicEnv("NEXT_PUBLIC_X", process.env.NEXT_PUBLIC_X)` (`src/lib/public-env.ts`). The
  second argument is the literal read Next inlines; it keeps each bundle as small as before
  (a shared map of all names would ship to every route and exceed the marketing budget). In
  request mode the served value wins in the browser and the runtime env on the server.
  `src/lib/runtime-config.ts` parses `publicEnvSource()`, which is `process.env` in build mode.
- CSP in request mode: `next.config.ts` leaves the CSP out of its build-time headers and the
  proxy sets it per response with the same `buildSecurityHeaders`, from the runtime env.
- CDN: `NEXT_PUBLIC_ASSET_PREFIX` (unset = same origin) sets `assetPrefix` and adds the origin
  to `script-src`, `style-src`, `font-src`, `img-src`. `PUBLIC_ASSET_CACHE_CONTROL` (unset =
  Next default) sets `Cache-Control` for `/brand`, `/fonts`, `/images`; `immutable` is refused
  because those files are not content-hashed (`/_next/static` already is immutable). Both are
  build-time, so one image across environments needs one CDN host.
- Tests: `src/lib/public-env*.test.ts`, `src/lib/runtime-config-script.test.ts`,
  `src/proxy-runtime-config.test.ts`, `config/next-config.test.ts`, and the Playwright project
  `chromium-runtime-config` (`e2e/runtime-config.spec.ts`): it builds into `.next-e2e-runtime`
  in request mode with one API URL, starts the standalone server with another, and checks that
  the login page, `/runtime-config.js`, and the CSP use the runtime one and that
  `node scripts/check-prerendered-routes.mjs --dist-dir .next-e2e-runtime` passes. That build
  takes a few minutes the first time the suite starts.

### Agent run progress (R13-09, 1.3.0)

`AgentRunProgress` (`src/components/workspace/AgentRunProgress.tsx`) shows what an agent run
did: each step (the model's decision, each tool with a plain-language purpose and its
outcome, the grounded final answer), tokens against the run budget, cached input tokens,
cost, and cache hits. It reads `usage` from `GET /agent/runs/{id}` (tool-loop runs) and falls
back to the tool calls of a plan run. It shows a distinct state when a budget ended the run
(`outcome.budget_reached`: steps, tool calls, time, tokens, cost, or repeated calls; the run
still answered with its evidence) and when it waits for approval. It renders counts and tool
names only, never arguments or results. The component is used in the detail of an agent
task and in the chat evidence panel timeline. The admin agent policy page lists each tool's
specification tokens against the tool spec cap and the environment default run budgets
(`GET /admin/agent-policy`, owner/admin only; forbidden, error, and rate-limit states come
from the shared state components). Strings live in `agentWorkspace.progress` and
`agentWorkspace.policy` in all six locale files. The Playwright spec
`e2e/agent-run-progress.spec.ts` covers an approval pause and resume.

### Agent workflows

`components/workspace/tasks/` holds the task page. `NewTaskForm` with `use-task-form.ts` asks
for the kind of task, the text, and the sources, and offers fitting documents
(`POST /agent/workflows/documents`) when no source was chosen. `WorkflowSteps` lists the steps
of a run, `TaskReport` shows `outcome.report` with the source numbers and the preview of the
chat, and `report-text.ts` writes the Markdown for copy and download. Strings live in
`agentWorkspace.workflowSteps` and `agentWorkspace.report` in all six locale files.
`e2e/agent-workflow.spec.ts` covers the way from the form to the report.

### AI Protect (R19-10, 1.9.0)

The `/protect` area shows what the assistant, agents, and MCP clients did with the data of the
organization, and where sensitive content is. The routes are thin; the content is in
`src/components/protect/`.

- AI security: `/protect` (issues and restricted topics per day), `/protect/issues` (list, filters,
  drawer with facts, review, and timeline; `/protect/issues/{id}` is the target of notifications),
  `/protect/policies`.
- Sensitive content: `/protect/content`, `/protect/findings`, `/protect/scan-policies`,
  `/protect/detectors` (with a test panel).
- `/protect/settings`: retention, the monitoring notice, and scope labels. The labels of one
  collection are set in the collection drawer.

Access follows permissions, not roles: `ai_security:view` opens the area (the menu entry is not shown
without it), `ai_security:manage` shows the actions, and `ai_security:view_content` shows the button
for prompts and answers. The backend checks all three again.

- Opening an issue and showing its text are audited, so neither is prefetched or refetched on its
  own. A realtime event `ai_security.issue` refreshes the list only. Shown text leaves the query
  cache when the panel closes.
- Findings hold counts and places. The browser never receives matched text.
- The threshold fields of a policy follow the JSON Schema that the API sends, and only values that
  differ from the default are stored.
- `recharts`, the dialogs, and the drawer load on demand. A day without monitoring is a grey column
  and a "Not monitored" row, never a zero; every chart has a table.
- `MonitoringNotice` tells every member that AI activity is monitored, until they close it. It comes
  back in another organization or when the retention period changes.
- Types come from the Zod schemas in `src/lib/schemas/{ai-security,content-protection}.ts`. Texts are
  in the namespace `protect` in all six locale files.

### Rich answers (R05-12, 0.9.0)

- Chat answers, the streaming answer, and the shared answer and shared session pages render
  through `src/components/chat/rich-answer/AnswerText.tsx`. With
  `NEXT_PUBLIC_CHAT_RICH_ANSWERS` on, `RichAnswer.tsx` (`react-markdown`) loads with
  `React.lazy`; until it arrives, and with the flag off, the answer is plain text with the
  previous typography (`whitespace-pre-wrap`). `StreamingMessage` preloads the renderer when a
  question is sent. The renderer chunk is about 120 KB raw / 36 KB gzip and is in no route's
  first load.
- Safety (docs/11 "Rich answer rendering"): `skipHtml`, no raw-HTML plugin, element allowlist
  (`p br strong em del code pre blockquote ul ol li a hr h3 h4`, `unwrapDisallowed`), headings
  above `h3` mapped down, images shown as their alt text, links limited to absolute `http`,
  `https`, `mailto` (`safeUrlTransform`; anything else drops the `href`) with
  `rel="noopener noreferrer nofollow"` and `target="_blank"`. Renderers
  (`markdown-components.tsx`) pass no attribute from the Markdown tree to the DOM.
- Citations: markers `[1]`, `[1, 2]`, `[CIT-01]` become `CitationMarkerChip`
  (`ChatCitationChips.tsx`) when every number points at one of the answer's citations
  (`findCitationMarkers` in `chat-citations.ts`); never in code, code blocks, or link text. A
  chip opens the same preview as the source list. The backend sends no markers;
  `chat-sentence-links.ts` adds them behind verified statements. Provisional streamed text has no citations,
  so markers stay text until the finished turn replaces it.
- Streaming: the text is split into blocks at blank lines outside code fences
  (`markdown-blocks.ts`); closed blocks are memoised (their DOM nodes stay the same across
  deltas) and only the last block is parsed again. The streamed-text store already commits at
  most once per animation frame. A fence that is still open renders as plain `pre`. Blocks are
  parsed separately, so a reference-style link definition only applies inside its own block.
- Flag default decision (plan section 6), measured on this branch: `true`.
  (a) XSS corpus: `RichAnswer.security.test.tsx` (24 corpus cases plus targeted cases) renders
  no element or attribute outside the allowlist, no `on*` attribute, no unsafe `href`; the
  e2e answer runs no injected script. (b) Every valid marker renders as a chip (Vitest, shared
  page tests, `e2e/chat-rich-answers.spec.ts`). (c) The Playwright stream (four timed deltas
  over a mocked WebSocket) recorded 3 layout-shift entries (total 0.0051) and none with a
  source inside a closed block; Vitest checks that closed-block nodes keep their identity
  across deltas. (d) `/chat` first load went from 357.3 KB to 355.7 KB gzip (`npm run build`
  plus `node scripts/check-bundle-budgets.mjs`, before and after; the drop comes from the
  Sentry change below, and the rich renderer adds no first-load code beyond the small
  `AnswerText` wrapper and chip). Set `NEXT_PUBLIC_CHAT_RICH_ANSWERS=false` to go back to
  plain text. Tables (GFM) are deferred.
- Tests: `src/components/chat/rich-answer/*.test.tsx`, `SharedAnswerPage.test.tsx`,
  `SharedSessionPage.test.tsx`, `tests/ChatThread.richAnswers.test.tsx`, and
  `e2e/chat-rich-answers.spec.ts` (Playwright project `chromium-chat-ws`, which builds with
  `NEXT_PUBLIC_CHAT_RICH_ANSWERS=true`).

### Sentry SDK (R07-11, 0.9.0)

- `src/lib/observability/index.ts` is the only entry point. Without `NEXT_PUBLIC_SENTRY_DSN`
  every call is a no-op and nothing is imported or sent (`e2e/security-headers.spec.ts`
  checks that no Sentry request happens and no SDK loads). With a DSN, the client named by
  `NEXT_PUBLIC_SENTRY_CLIENT` loads on first use: `sdk` (default) is
  `src/lib/observability/sentry-sdk.ts`, which imports `@sentry/browser`; `legacy` is the
  previous hand-rolled envelope client (`sentry.ts`; deprecated 0.9.0, kept in 1.0.0,
  removal 1.1.0). Breadcrumbs
  added before the client is ready are queued (at most 50).
- SDK settings: `dsn`, `environment` (`NEXT_PUBLIC_SENTRY_ENVIRONMENT`, else `NODE_ENV`),
  `release` (`NEXT_PUBLIC_SENTRY_RELEASE`), `sampleRate`
  (`NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE`, clamped to 0..1, default 1), `tracesSampleRate: 0`,
  `defaultIntegrations: false` with only inbound filters (`eventFiltersIntegration` in 11.x),
  function-to-string, linked errors, dedupe, and global handlers; no Replay, tracing, console
  or DOM breadcrumbs. `dataCollection` turns off user, cookie, header, body, and query
  collection (the 11.x replacement of `sendDefaultPii: false`).
- `beforeSend` and `beforeBreadcrumb` use `scrubSentryEvent` and `scrubSentryBreadcrumb`
  (`redaction.ts`): query strings and fragments are cut from URLs (reset and verification
  tokens live in fragments), emails, bearer tokens, and JWTs are masked, `user`, request
  bodies, cookies and headers are dropped, and extra data goes through the existing key-based
  redaction (prompts, questions, answers, content, input, document text).
- Tunnel: `NEXT_PUBLIC_SENTRY_URL` is an operator link shown to admins, not a tunnel. Set
  `NEXT_PUBLIC_SENTRY_TUNNEL` to a same-origin path (for example `/monitoring/sentry`,
  validated at build) that your reverse proxy forwards to Sentry; the SDK then posts there and
  the CSP leaves the DSN host out of `connect-src`. Without a tunnel, or with the legacy
  client, the DSN origin stays in `connect-src`.
- Source maps are not uploaded by the build. Uploading them needs a Sentry auth token and is an
  operator step (for example `sentry-cli sourcemaps upload` in the release pipeline).
- Tests: `src/lib/observability/sentry-sdk.test.ts` (not loaded without a DSN, init options,
  scrubbing, legacy fallback, failures stay silent), `index.test.ts`, and
  `config/security-headers.test.ts` / `config/build-env-validation.test.ts` for the tunnel.

### Accessibility checks (0.9.0)

- `e2e/a11y.spec.ts` runs axe (`@axe-core/playwright`, tags `wcag2a`, `wcag2aa`, `wcag21a`,
  `wcag21aa`) on `/en`, `/en/product`, `/en/pricing`, `/en/security`, `/en/contact`,
  `/en/login`, `/ar`, `/en/forgot-password`, `/en/reset-password`, `/en/verify-email`, and,
  with a mocked admin session and an API that answers every call
  with an empty page, on `/dashboard`, `/documents`, `/chat`, `/settings`, `/admin`,
  `/admin/bots`, `/admin/email`. A violation with impact `serious` or `critical` fails
  unless `e2e/a11y-allowlist.json` lists it as `{rule, page, selector, reason, follow_up}`;
  an entry that no longer matches a violation fails as stale. On failure the full axe result
  is attached to the test report.
- Since 1.0.0 (D2) the allowlist is empty (`[]`; the loader stays): the 23 former
  `label-content-name-mismatch` entries are fixed. The workspace switcher, the full search
  bar, and the profile button take their name from their visible text plus a visually hidden
  hint (`workspaceSwitcher.openMenuHint`, `appShell.openSearch`, `appShell.profileMenu`); the
  chat scope selector trigger does the same with its visible summary; the avatar target
  without a photo is named `<initials>, <label>`. Select these controls by a name pattern
  (for example `/Profile menu$/`), not by the exact old string.
- The admin usage-adoption page charts `account_funnel` (invited, accepted, verified,
  first sign-in) with loading, empty, and error states
  (`AdminUsageAdoptionAccountFunnel`, messages under `adminUsageAdoption.accountFunnel`).
- Fixed in 0.9.0: the rerank switch on the profile tab had no name; low-contrast text in the
  onboarding checklist, chat sidebar heading, scope label and composer hint, profile notes,
  dashboard disabled actions, and admin status badges. The public pages had no serious or
  critical violation.
- Allowlisted (23 entries, 5 controls): the header search button, workspace switcher, profile
  menu button, avatar upload target, and chat scope selector have names that do not contain
  their visible text
  (`label-content-name-mismatch`). Renaming them changes names that many unit and e2e tests
  select by; each entry names the follow-up.
- **Packages that add a page add it to `PUBLIC_PAGES` or `APP_PAGES` in `e2e/a11y.spec.ts`**
  and fix or allowlist (with a reason) what axe reports.

### Automations

Only while the organization has the flag `automations`; the navigation lists the two pages once the
flag is known to be on (`optIn` in `src/lib/navigation/definition.ts`).

| Address                                | Content                                                                                  |
| -------------------------------------- | ---------------------------------------------------------------------------------------- |
| `/automations`                         | "What's new": results, newest first; `?show=unread` for new ones. First steps when empty |
| `/automations?tab=mine`                | Own automations with time, last result and state                                         |
| `/automations?result=`, `?automation=` | Opens one result or one automation; notices and e-mails link here                        |
| `/admin/ai/automations`                | Switches, monthly budget, automations of all people without their settings or results    |

Code is in `src/components/automations/` (`start`, `card`, `results`, `mine`, `chat`, `shared`) and
`src/components/admin/automations/`.

- One card (`card/AutomationCard.tsx`) creates and edits: what, when, where; the rest has a default
  under "More options". A new one shows a real result (`POST /automations/preview`) before "Turn on";
  the preview belongs to the settings, so a change of the time keeps it and a change of place does
  not. One idempotency key per card.
- Sentences for codes of the server (states, reasons, outcomes, refusals) are in `shared/`; an
  unknown code becomes a general sentence. Text of a result is shown as text, never as HTML.
- "Repeat this question" below a chat answer (`chat/RepeatQuestionButton.tsx`) and all drawers load
  on demand, because the chat is close to its bundle limit.
- `/chat?question=` puts a text into the empty composer and never sends it.
- The live event `automation.result` refreshes lists; a run somebody waits for is also polled.
- Browser flow: `e2e/automations.spec.ts`.

### Evaluations

| Address                                                   | Content                                                                                       |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `/evaluations`                                            | Question sets with last result, change and schedule; `?runId=` of older links opens the check |
| `/evaluations/sets/[setId]`                               | Questions (with import, chat feedback, problems, languages, versions), Runs, Pass marks       |
| `/evaluations/runs`                                       | All checks, and models compared                                                               |
| `/evaluations/runs/[runId]`                               | Result, the questions that went wrong first, numbers, settings                                |
| `/evaluations/runs/[runId]/compare`                       | This check beside the reference or an earlier one                                             |
| `/evaluations/schedules`                                  | Checks that start on their own                                                                |
| `/evaluations/calibration`                                | The AI judge beside ratings of people; linked from Runs                                       |
| `/evaluations/ab-tests`, `/evaluations/ab-tests/[testId]` | A/B tests                                                                                     |

Code is in `src/components/evaluations/`, one folder per page, with common parts in `shared/`.
**Check quality** (`check/`) is the only way to start a check; it asks the server for the cost
(`dry_run`) before Start, and its closed Advanced part names every default.

- "Last result" is `summary.overall_score` and "Change" is the difference to the finished check
  before it. Both come from one `GET /evaluations/runs?limit=200` for all rows. A set whose last
  check is older than those says so instead of showing a number.
- Both run engines work. Cancel, retry, reference, question filters on the server and the
  statistical comparison need `FEATURE_ENABLE_EVALUATION_RUN_ENGINE_V2`: they are shown by the
  `engine` of a check, and settings that need it are hidden while the flag is off.
- "Schedules" is not in the navigation while `FEATURE_ENABLE_EVALUATION_SCHEDULES` is off. The page
  still opens, so that earlier schedules can be paused or deleted.
- Owners and admins see the actions; others read. A hidden answer is shown as hidden.
- Progress follows the `evaluation.run` realtime event and polls when the stream is not connected.
- Browser flows: `e2e/evaluation-runs.spec.ts`, whose mocks refuse query parameters the API does
  not declare.

## Overview pages

`/insights` and `/admin` use `DashboardTemplate`: what needs attention, figures, charts, lists.

- Use typed API clients and show explicit loading, empty, and error states.
- API errors are parsed by `src/lib/api/errors.ts`: `normalizeBackendError` reads the backend envelope (`error.code`, `error.message`, `error.request_id`, `error.details`) first, then falls back to the legacy `detail` alias and older shapes. `error.details` is preferred for validation lists.
- Preserve permission-aware behavior for organization-scoped data.

## Settings Dashboard

`/settings` redirects since UI-02. Its four tabs are pages now, each with progressive backend
rollout: a section shows a clear unavailable state for an endpoint that is not live yet.

| Former `?tab=` value | Page                                                                                 |
| -------------------- | ------------------------------------------------------------------------------------ |
| `profile`            | `/user/profile`                                                                      |
| `organization`, none | `/admin/organization`; defaults, processing and answer settings have their own pages |
| `security`           | `/admin/security/policy`                                                             |
| `billing`            | `/admin/organization/billing`                                                        |

Who may not open the target page gets their profile instead (`SettingsRedirect`).

### Backend endpoints

Set `NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS=false` only after all endpoints for a given tab are live and tested.

**Profile tab** - `src/lib/api/profile.ts`

| Env var                                  | Default path       | Methods       | Notes                      |
| ---------------------------------------- | ------------------ | ------------- | -------------------------- |
| `NEXT_PUBLIC_PROFILE_ME_URL`             | `/me`              | `GET` `PATCH` | User profile read/update   |
| `NEXT_PUBLIC_PROFILE_PREFERENCES_URL`    | `/me/preferences`  | `GET` `PATCH` | Personal preferences       |
| `NEXT_PUBLIC_PROFILE_SIGN_OUT_ALL_URL`   | `/me/sign-out-all` | `POST`        | Revoke all other sessions  |
| `NEXT_PUBLIC_PROFILE_DELETE_ACCOUNT_URL` | `/me`              | `DELETE`      | Permanent account deletion |

The profile page (UI-08) saves name, language, time zone, answer defaults and notifications with one
save bar; password, photo and account actions apply at once. The app has one light theme: a `theme`
stored by an older version is ignored, and the other stored preferences are kept.

**Security tab** - `src/lib/api/security.ts`

| Env var                                        | Default path                    | Methods        | Notes                             |
| ---------------------------------------------- | ------------------------------- | -------------- | --------------------------------- |
| `NEXT_PUBLIC_SECURITY_SESSIONS_URL`            | `/security/sessions`            | `GET`          | List active sessions              |
| `NEXT_PUBLIC_SECURITY_REVOKE_SESSION_URL`      | `/security/sessions`            | `DELETE /{id}` | Revoke one session                |
| `NEXT_PUBLIC_SECURITY_REVOKE_ALL_SESSIONS_URL` | `/security/sessions/revoke-all` | `POST`         | Revoke all other sessions         |
| `NEXT_PUBLIC_SECURITY_LOGIN_POLICY_URL`        | `/security/login-policy`        | `GET` `PATCH`  | Login policy (owner/admin)        |
| `NEXT_PUBLIC_SECURITY_POSTURE_URL`             | `/security/posture`             | `GET`          | Security posture summary          |
| `NEXT_PUBLIC_SECURITY_AUDIT_URL`               | `/security/audit-events`        | `GET`          | Recent audit events (owner/admin) |
| `NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL`     | _(empty)_                       | link           | Optional password-change link     |
| `NEXT_PUBLIC_SECURITY_AUDIT_EXPORT_URL`        | _(empty)_                       | link           | Optional audit export download    |

**Organization tab** - `src/lib/api/organization.ts`, `src/lib/api/team.ts`

| Env var                                            | Default path                    | Methods       | Notes                       |
| -------------------------------------------------- | ------------------------------- | ------------- | --------------------------- |
| `NEXT_PUBLIC_ORGANIZATION_PROFILE_URL`             | `/organization`                 | `GET` `PATCH` | Org profile read/update     |
| `NEXT_PUBLIC_ORGANIZATION_SETTINGS_URL`            | `/organization/settings`        | `GET` `PATCH` | Workspace defaults (admin+) |
| `NEXT_PUBLIC_ORGANIZATION_INGESTION_URL`           | `/organization/ingestion`       | `GET` `PATCH` | Ingestion config (admin+)   |
| `NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL`                | `/team/members`                 | `GET`         | List team members (admin+)  |
| `NEXT_PUBLIC_TEAM_MEMBERS_INVITE_URL`              | `/team/members/invite`          | `POST`        | Invite member (admin+)      |
| `NEXT_PUBLIC_TEAM_MEMBER_ROLE_UPDATE_URL_TEMPLATE` | `/team/members/{memberId}/role` | `PATCH`       | Update role (admin+)        |
| `NEXT_PUBLIC_TEAM_MEMBER_REMOVE_URL_TEMPLATE`      | `/team/members/{memberId}`      | `DELETE`      | Remove member (admin+)      |
| `NEXT_PUBLIC_ORGANIZATION_TRANSFER_OWNERSHIP_URL`  | _(empty)_                       | `POST`        | Transfer ownership (owner)  |
| `NEXT_PUBLIC_ORGANIZATION_ARCHIVE_URL`             | _(empty)_                       | `POST`        | Archive org (owner)         |
| `NEXT_PUBLIC_ORGANIZATION_EXPORT_URL`              | _(empty)_                       | `GET`         | Export org data (owner)     |
| `NEXT_PUBLIC_ORGANIZATION_DELETE_URL`              | _(empty)_                       | `DELETE`      | Delete org (owner)          |

**Billing tab** - `src/lib/api/billing.ts`

| Env var                                  | Default path              | Methods | Notes                                        |
| ---------------------------------------- | ------------------------- | ------- | -------------------------------------------- |
| `NEXT_PUBLIC_BILLING_PLAN_URL`           | `/billing/plan`           | `GET`   | Plan info (billing_admin/owner)              |
| `NEXT_PUBLIC_BILLING_USAGE_URL`          | `/billing/usage`          | `GET`   | Usage metrics (billing_admin/owner)          |
| `NEXT_PUBLIC_BILLING_QUOTAS_URL`         | `/billing/quotas`         | `GET`   | Quota status (billing_admin/owner)           |
| `NEXT_PUBLIC_BILLING_INVOICES_URL`       | `/billing/invoices`       | `GET`   | Invoice list (billing_admin/owner)           |
| `NEXT_PUBLIC_BILLING_CONTACT_URL`        | `/billing/contact`        | `GET`   | Billing contact read (billing_admin/owner)   |
| `NEXT_PUBLIC_BILLING_CONTACT_UPDATE_URL` | `/billing/contact`        | `PATCH` | Billing contact update (billing_admin/owner) |
| `NEXT_PUBLIC_BILLING_PORTAL_SESSION_URL` | `/billing/portal-session` | `POST`  | Create billing portal session                |

Payments (0.9.0, R09-03), `src/components/settings/billing/PaymentsSection.tsx`:

- Uses fixed paths, no env var: `GET /billing/subscription`, `GET /billing/plans`, `POST /billing/checkout-session`, `POST /billing/subscription/preview-change`, `/change`, `/cancel`, `/resume`, and `POST /billing/portal-session` for **Manage payment method** (the provider's hosted Customer Portal; shown with a live subscription to `billing:manage` holders, followed only when the returned URL is `https`) (typed clients in `src/lib/api/billing.ts` from the generated schema).
- Renders nothing while `payments_enabled` is false (backend `BILLING_PROVIDER=none`), or when the subscription request fails, so the tab looks as before.
- `PlanPicker` (month/year switch), `ChangePlanDialog` (proration preview first, then the change), `CancelSubscriptionDialog` (cancel at period end), `SubscriptionStatusBanner` (past due with the grace end; cancel scheduled with Resume), `InvoiceSection` (hosted invoice links open in a new tab with `rel="noopener noreferrer"`; non-https links are not rendered).
- Checkout redirects only to an `https` URL returned by the API. On return with `?checkout=success` the tab polls the subscription every 2 s for up to 30 s, then invalidates the billing queries; `?checkout=cancel` shows a notice.
- Every action needs `billing:manage` and sends a fresh `Idempotency-Key` (one per dialog, so a retry cannot repeat a plan change); viewing needs `billing:view`. Strings: `settings.billing.payments` in all six locales. Tests: `PaymentsSection.msw.test.tsx`, `e2e/billing.spec.ts` (mocked API, checkout page intercepted).

### Role and permission matrix

| Capability                                               | owner | admin | member    | viewer    |
| -------------------------------------------------------- | ----- | ----- | --------- | --------- |
| Profile - view/edit own profile and preferences          | yes   | yes   | yes       | yes       |
| Profile - sign out all devices                           | yes   | yes   | yes       | yes       |
| Profile - delete account                                 | yes   | yes   | yes       | yes       |
| Organization - view org profile                          | yes   | yes   | read-only | read-only |
| Organization - edit workspace defaults                   | yes   | yes   | no        | no        |
| Organization - team invite / role / remove               | yes   | yes   | no        | no        |
| Organization - danger zone (transfer / archive / delete) | yes   | no    | no        | no        |
| Security - view / revoke own sessions                    | yes   | yes   | yes       | yes       |
| Security - login policy (view/edit)                      | yes   | yes   | read-only | read-only |
| Security - security posture                              | yes   | yes   | no        | no        |
| Security - audit events                                  | yes   | yes   | no        | no        |
| Billing - view                                           | yes   | yes   | no        | no        |
| Billing - manage subscription/contact                    | yes   | yes   | no        | no        |

### Sensitive-value redaction

- **Auth tokens**: access tokens are never rendered. Refresh sessions are backend-managed via HttpOnly cookies, and the UI only shows a cookie/status indicator.
- **Passwords**: never exposed; password-change actions use the configurable external link `NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL`.
- **Billing card data**: card numbers, CVVs, and expiry dates are never displayed - subscription and card management always redirect to an external billing portal session.
- **API keys and signing secrets**: never shown in any settings view.
- **Raw chunk text, prompts, and retrieved document content**: chunking profile sections display stats only (token counts, strategy, reason codes) - never raw text.
- **Backend error messages**: never rendered verbatim; only safe request/trace IDs from `ApiClientError` payloads are exposed.
- Audit export transmits sanitized metadata only - no raw document text or prompt content.

### Local fallback for preferences

Only safe personal UI preferences are stored locally. No tokens, session data, or backend-derived private content are ever saved to local storage.

When `NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK=true` (default in non-production and when explicitly set):

1. Preferences are written to `localStorage` key `rudix.settings.preferences.v1` on every save.
2. On load: remote endpoint is tried first; local storage is used as fallback; factory defaults apply when both are absent.
3. Set `NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK=false` in production to remove the local fallback and make remote failures throw.

Fields covered: `defaultTopK`, `confidenceThreshold`, `rerankEnabled`, `developerMode`, `answerDetailLevel`, `showConfidenceScore`, `expandCitations`, and all `notifications.*` booleans. The RAG profile settings tab also exposes rerank provider/model, timeout, batch size, candidate limits, and fallback behavior controls.

Profile, Organization, Security, and Billing tabs do **not** use local fallback - they show unavailable states when backend endpoints are missing.

### Rollout notes

The settings tabs support progressive rollout. Leave any endpoint URL empty to show an unavailable state for that section, or point it at a live backend endpoint when ready:

1. Set the relevant `NEXT_PUBLIC_<GROUP>_*_URL` env vars to point at real backend endpoints.
2. Leave any endpoint URL empty when the backend is not yet implemented - the UI shows an unavailable state instead of an error.
3. Set `NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS=false` only after a tab's full endpoint set is live and tested.

The settings E2E spec (`e2e/settings.spec.ts`) verifies unavailable-state behavior, token-flag redaction, and permission-aware tab access against stubs - no real backend is required.

### Testing Settings locally

```bash
# 1. Start the dev server - all tabs load; backend sections show unavailable state
npm run dev
# Navigate to http://localhost:3000/settings

# 2. Unit tests: API clients and Zod schemas
npm run test -- src/lib/api/settings.test.ts src/lib/schemas/settings.test.ts

# 3. Component tests: all four tab components and supporting sections
npm run test -- src/components/settings/

# 4. MSW contract tests: 501 stubs and 422 validation-error contracts
npm run test -- src/test/msw/settings-contracts.msw.test.ts

# 5. E2E smoke tests: auth redirect, tab nav, redaction, role-gating, save/discard
npm run test:e2e -- e2e/settings.spec.ts
```

## Setup

### 1. Install dependencies

```bash
cd frontend
npm install
```

### 2. Configure environment

Create a local env file:

```bash
cp .env.example .env.local
```

Required values:

```env
NEXT_PUBLIC_DEPLOYMENT_ENV=development
NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
NEXT_PUBLIC_APP_URL=http://localhost:3000
NEXT_PUBLIC_QUERY_STALE_TIME_MS=10000
NEXT_PUBLIC_QUERY_RETRY_COUNT=1
NEXT_PUBLIC_DASHBOARD_MAX_DOCUMENT_ROWS=1000
NEXT_PUBLIC_DASHBOARD_MAX_CHAT_SESSION_ROWS=1000
NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE=false
NEXT_PUBLIC_CHAT_MAX_INDEXED_DOCS=200
NEXT_PUBLIC_REALTIME_ENABLED=false
NEXT_PUBLIC_REALTIME_FALLBACK_POLL_MS=15000
NEXT_PUBLIC_TABLE_VIRTUALIZE_MIN_ROWS=200
NEXT_PUBLIC_CHAT_SESSION_LIST_LIMIT=10
NEXT_PUBLIC_CHAT_TOP_K_MIN=1
NEXT_PUBLIC_CHAT_TOP_K_MAX=20
NEXT_PUBLIC_CHAT_TOP_K_DEFAULT=5
NEXT_PUBLIC_CHAT_AGENTIC_ENABLED=true
NEXT_PUBLIC_CHAT_AGENTIC_DEFAULT=false
NEXT_PUBLIC_AGENT_RUN_POLL_INTERVAL_MS=3000
NEXT_PUBLIC_MAX_UPLOAD_SIZE_MB=25
NEXT_PUBLIC_AUTH_PROVIDER=app
NEXT_PUBLIC_FEATURE_DEVELOPER_MODE=false
NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED=true
NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS=true
NEXT_PUBLIC_ANALYTICS_ENABLED=true
NEXT_PUBLIC_MATOMO_URL=http://localhost:8081
NEXT_PUBLIC_MATOMO_SITE_ID=1
NEXT_PUBLIC_AUTH_LOGIN_URL=
NEXT_PUBLIC_AUTH_SSO_URL=
NEXT_PUBLIC_AUTH_FORGOT_PASSWORD_URL=
NEXT_PUBLIC_AUTH_LOCAL_FALLBACK=true
NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN=
NEXT_PUBLIC_AUTH_DEFAULT_REFRESH_TOKEN=
NEXT_PUBLIC_AUTH_REFRESH_URL=
# Read a 0.6.x localStorage session once (removal deferred past 0.8.0)
NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ=true
# Server env, read per request by src/proxy.ts: off | enforce
RUDIX_ROUTE_GATE=off
RUDIX_SESSION_HINT_COOKIE_NAME=rudix_session_hint
# Development-only: NEXT_PUBLIC_AUTH_LOCAL_FALLBACK, NEXT_PUBLIC_AUTH_LOCAL_PASSWORD,
# NEXT_PUBLIC_AUTH_SIGNUP_LOCAL_FALLBACK, NEXT_PUBLIC_AUTH_SIGNUP_LOCAL_PASSWORD,
# NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN and NEXT_PUBLIC_AUTH_DEFAULT_REFRESH_TOKEN
# are baked into the browser bundle. `next build` fails when any is set to
# `true` / non-empty with NEXT_PUBLIC_DEPLOYMENT_ENV=staging or production.
NEXT_PUBLIC_AUTH_LOGOUT_URL=
NEXT_PUBLIC_AUTH_REFRESH_SKEW_SECONDS=60
NEXT_PUBLIC_TEAM_MEMBERS_LIST_URL=/team/members
NEXT_PUBLIC_TEAM_MEMBERS_INVITE_URL=/team/members/invite
NEXT_PUBLIC_TEAM_MEMBER_ROLE_UPDATE_URL_TEMPLATE=/team/members/{memberId}/role
NEXT_PUBLIC_TEAM_MEMBER_REMOVE_URL_TEMPLATE=/team/members/{memberId}
NEXT_PUBLIC_SETTINGS_PREFERENCES_LOAD_URL=
NEXT_PUBLIC_SETTINGS_PREFERENCES_SAVE_URL=
NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK=true
NEXT_PUBLIC_SETTINGS_BILLING_URL=
NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL=
NEXT_PUBLIC_HELP_DOCS_URL=
NEXT_PUBLIC_HELP_SUPPORT_URL=
NEXT_PUBLIC_HELP_SHORTCUTS_URL=
NEXT_PUBLIC_HELP_README_URL=
NEXT_PUBLIC_PUBLIC_SITE_URL=http://localhost:3000
NEXT_PUBLIC_PUBLIC_APP_URL=
NEXT_PUBLIC_PUBLIC_PRODUCT_URL=
NEXT_PUBLIC_PUBLIC_SOLUTIONS_URL=
NEXT_PUBLIC_PUBLIC_SECURITY_URL=
NEXT_PUBLIC_PUBLIC_PRICING_URL=
NEXT_PUBLIC_PUBLIC_DOCS_URL=
NEXT_PUBLIC_PUBLIC_DEMO_URL=
NEXT_PUBLIC_PUBLIC_CONTACT_URL=
NEXT_PUBLIC_PUBLIC_SECURITY_CONTACT_URL=
NEXT_PUBLIC_PUBLIC_STATUS_URL=
NEXT_PUBLIC_PUBLIC_LOGIN_URL=
NEXT_PUBLIC_CONTACT_SUBMIT_API_URL=
NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO=
NEXT_PUBLIC_CONTACT_SUBMIT_EXTERNAL_URL=
NEXT_PUBLIC_CONTACT_SCHEDULER_URL=
NEXT_PUBLIC_CONTACT_CAPTCHA_PROVIDER=
NEXT_PUBLIC_CONTACT_CAPTCHA_SITE_KEY=
NEXT_PUBLIC_ADMIN_MONITORING_URL=
NEXT_PUBLIC_SENTRY_DSN=
NEXT_PUBLIC_SENTRY_RELEASE=
NEXT_PUBLIC_SENTRY_ENVIRONMENT=
NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE=1
NEXT_PUBLIC_SENTRY_CLIENT=sdk
NEXT_PUBLIC_SENTRY_TUNNEL=
NEXT_PUBLIC_CHAT_RICH_ANSWERS=true
NEXT_PUBLIC_ADMIN_USAGE_EXPORT_URL=
NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS=
NEXT_PUBLIC_ORGANIZATION_ONBOARDING_RESUME_URL=
NEXT_PUBLIC_ORGANIZATION_ONBOARDING_SAVE_URL=
NEXT_PUBLIC_ORGANIZATION_ONBOARDING_COMPLETE_URL=
NEXT_PUBLIC_ORGANIZATION_ONBOARDING_LOCAL_FALLBACK=true
NEXT_PUBLIC_SUPPORT_URL=
NEXT_PUBLIC_SUPPORT_EMAIL=
```

`NEXT_PUBLIC_DASHBOARD_MAX_DOCUMENT_ROWS` and `NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE` are still
accepted but no longer read: organization figures moved from `/insights` to `/admin`.

`NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_APP_URL` are required and validated at startup/build time.
Set `NEXT_PUBLIC_DEPLOYMENT_ENV=staging` or `production` for deployed builds; those environments require
HTTPS public URLs and reject `localhost`/loopback API or app URLs. Missing, invalid, or unsafe values stop
production builds and render a safe startup error in runtime environments.

Use these exact public frontend values for Rudix-hosted deployments:

| Environment | `NEXT_PUBLIC_APP_URL`          | `NEXT_PUBLIC_API_URL`                     |
| ----------- | ------------------------------ | ----------------------------------------- |
| Staging     | `https://staging.getrudix.com` | `https://api-staging.getrudix.com/api/v1` |
| Production  | `https://getrudix.com`         | `https://api.getrudix.com/api/v1`         |

Because these values are bundled by Next.js during `npm run build`, updating the container environment
after the image is built will not change the API target. Rebuild the frontend image after changing any
`NEXT_PUBLIC_*` value. As a safety net, browser runtime config on `staging.getrudix.com` and
`getrudix.com` replaces a stale loopback API URL with the matching public HTTPS API endpoint, but this
does not replace setting the correct build-time environment.

Do not place private secrets (API keys, service tokens, signing secrets) in any `NEXT_PUBLIC_*` variable.  
Only non-sensitive values intended for browser exposure should use the `NEXT_PUBLIC_` prefix.

If `NEXT_PUBLIC_AUTH_PROVIDER=app` and `NEXT_PUBLIC_AUTH_LOGIN_URL` is empty, set `NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN` to a valid backend app token. The backend manages refresh sessions through HttpOnly cookies, so the frontend no longer stores or sends refresh tokens in browser storage.
If refresh/logout endpoints are available, set `NEXT_PUBLIC_AUTH_REFRESH_URL` and `NEXT_PUBLIC_AUTH_LOGOUT_URL`; otherwise refresh can still use `/auth/token/refresh` with the cookie-backed session.
Set `NEXT_PUBLIC_FEATURE_DEVELOPER_MODE=true` to default the Settings preference toggle to developer mode.
Set `NEXT_PUBLIC_CHAT_FEEDBACK_ENABLED=true` to show chat feedback controls.
Set `NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED=false` to hide CSV export actions globally, even when export URLs are configured.
Set `NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS=false` to require full backend endpoint coverage before any Settings tab action is enabled; keep `true` (the default) while backend stubs are in place.
Team-management endpoints default to `/team/members*` on the same API base; keep these values unless your deployment uses custom routes.
Settings endpoint URLs default to the paths shown in `.env.example`; configure each URL to point at your backend or leave empty to show an unavailable state for that section (see [Settings Dashboard](#settings-dashboard) for the full endpoint table).
Set `NEXT_PUBLIC_SETTINGS_PREFERENCES_LOAD_URL` and `NEXT_PUBLIC_SETTINGS_PREFERENCES_SAVE_URL` to persist personal preferences remotely; leave both empty to use local storage only.
Set `NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK=false` in production to make remote preference failures throw instead of falling back to local storage.
Set `NEXT_PUBLIC_SETTINGS_BILLING_URL` to override the billing portal deep link shown in the Organization tab's admin action area.
Set `NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL` to show a change-password link in the Security tab (useful for external identity provider or password manager flows).
Set `NEXT_PUBLIC_SECURITY_AUDIT_EXPORT_URL` to enable the audit event export download in the Security tab.
Set `NEXT_PUBLIC_ADMIN_MONITORING_URL` to enable the Admin Monitoring card and deep link.
Set `NEXT_PUBLIC_SENTRY_DSN` to enable frontend observability event capture (breadcrumbs + sanitized exceptions). Leave it empty to keep monitoring disabled.
Set `NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE` to control client-side error sampling (`0` to disable transport, `1` for full sampling).
Set `NEXT_PUBLIC_SENTRY_CLIENT` to `legacy` to use the pre-0.9.0 hand-rolled client instead of the official SDK (`sdk`, default), and `NEXT_PUBLIC_SENTRY_TUNNEL` to a same-origin path your proxy forwards to Sentry (see "Sentry SDK").
Set `NEXT_PUBLIC_CHAT_RICH_ANSWERS=false` to render answers as plain text instead of sanitised Markdown (see "Rich answers").
Set `NEXT_PUBLIC_ADMIN_USAGE_EXPORT_URL` to enable CSV export from Admin Usage.
Set `NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS` (milliseconds) to auto-refresh `/admin/system-health`; leave empty or `0` to disable.
Set `NEXT_PUBLIC_CHAT_AGENTIC_ENABLED=false` to hide agentic-mode execution in chat.
Set `NEXT_PUBLIC_CHAT_AGENTIC_DEFAULT=true` to start chat in agentic mode by default.
Set `NEXT_PUBLIC_AGENT_RUN_POLL_INTERVAL_MS` to control timeline polling for non-terminal agent run statuses.
Set `NEXT_PUBLIC_PUBLIC_*` URLs to override public marketing navigation and CTA destinations.
Set `NEXT_PUBLIC_PUBLIC_SECURITY_CONTACT_URL` to route security-review CTAs to a dedicated contact endpoint or mailbox.
By default, the `/contact` form posts to `${NEXT_PUBLIC_API_URL}/contact`.
Set `NEXT_PUBLIC_CONTACT_SUBMIT_API_URL` only when you need to override that endpoint.
Set `NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO` to use a `mailto:` fallback when no API endpoint is configured.
Set `NEXT_PUBLIC_CONTACT_SUBMIT_EXTERNAL_URL` to route form submissions to a CRM/scheduling page when needed.
Set `NEXT_PUBLIC_CONTACT_SCHEDULER_URL` to show a secondary direct scheduling CTA on the contact page.
Set `NEXT_PUBLIC_CONTACT_CAPTCHA_PROVIDER` and `NEXT_PUBLIC_CONTACT_CAPTCHA_SITE_KEY` to enable CAPTCHA placeholder inputs for provider integration.

### 3. Start dev server

```bash
npm run dev
```

Open `http://localhost:3000`.

### Security headers

`next.config.ts` applies security headers to every route from `config/security-headers.mjs`: `nosniff`, `Referrer-Policy`, `Permissions-Policy`, `X-Frame-Options: DENY`, HSTS in staging/production, and a `Content-Security-Policy-Report-Only` header by default. Set `NEXT_PUBLIC_CSP_ENFORCE=true` (default `false`) to send the same policy as an enforced `Content-Security-Policy` header instead; flip it after a clean report-only period. Analytics, Sentry, API, and contact-submit (`NEXT_PUBLIC_CONTACT_SUBMIT_API_URL`, a `fetch` target) origins are added to the policy only when their `NEXT_PUBLIC_*` variables are set. The external submit and scheduler URLs are navigations and are not listed. When `NEXT_PUBLIC_CONTACT_CAPTCHA_PROVIDER` is `turnstile`, `hcaptcha`, or `recaptcha` (case-insensitive), that provider's script, frame, and connect hosts are allowed (and styles for hCaptcha); `frame-src` is `'none'` otherwise. Unknown providers add nothing. Fonts and icons are self-hosted, so the policy allows no Google Fonts hosts (R07-04). Set `NEXT_PUBLIC_CSP_REPORT_URI` to send violation reports to a collector. The `config/` directory is copied into the runtime image because `next.config.ts` imports it at `next start`. See `docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`.

## Scripts

| Command                     | Description                                                          |
| --------------------------- | -------------------------------------------------------------------- |
| `npm run dev`               | Start dev server                                                     |
| `npm run build`             | Build production bundle                                              |
| `npm run start`             | Run production server                                                |
| `npm run typecheck`         | TypeScript checks                                                    |
| `npm run lint`              | ESLint                                                               |
| `npm run test`              | Vitest tests                                                         |
| `npm run test:watch`        | Vitest watch mode                                                    |
| `npm run test:e2e`          | Playwright tests                                                     |
| `npm run api:generate`      | Regenerate TypeScript types from committed `openapi.json`            |
| `npm run api:check`         | Fail if generated types are stale (used in CI)                       |
| `npm run api:update-schema` | Fetch fresh `openapi.json` from running backend and regenerate types |

## API type generation

Frontend API types in `src/lib/api/generated/schema.d.ts` are generated from the backend's OpenAPI schema using [`openapi-typescript`](https://github.com/openapi-ts/openapi-typescript).

**Regenerate from committed schema** (no backend needed):

```bash
npm run api:generate
```

**Refresh schema from the backend code** (no running services; needs `make -C ../backend install`):

```bash
npm run api:update-schema
```

This exports the full schema with `backend/.venv/bin/python scripts/export_openapi.py`, formats `openapi.json` with Prettier, and regenerates `schema.d.ts`. `openapi.json` is the full export (every route), not a curated subset.

**Check for stale types** (runs automatically in CI via `make check-all` and the `OpenAPI contract` workflow, which also runs `export_openapi.py --check ../frontend/openapi.json` to catch a backend change without a regenerated schema):

```bash
npm run api:check
```

Every client module in `src/lib/api` derives its response, item and request types from the generated schema (R07-05); the only exceptions are the infrastructure modules (`request.ts`, `session.ts`, `auth.ts`, `errors.ts`, `query.ts`, `index.ts`) and the few allowlisted view models described in `### Generated API client (R07-05)`:

```ts
import type { components } from "@/lib/api/generated/schema";
import type { Served } from "@/lib/api/schema-helpers";
type Schemas = components["schemas"];

export type DocumentListResponse = Schemas["DocumentListResponse"];
export type ApiKey = Served<Schemas["ApiKeyResponse"]>;
```

When you add or change a Pydantic model on the backend, run `npm run api:update-schema` and commit both `openapi.json` and the updated `schema.d.ts`. A renamed or removed response field then fails `npm run typecheck` in every component that reads it.

The type-only helpers live in `src/lib/api/schema-helpers.ts`:

- `Served<T>` marks every field of a response type as present (FastAPI serialises defaults), recursively. Use it for response types only. Do not use it for routes that set `response_model_exclude_unset` (the agent trace routes), where optional keys can be absent.
- `Overlay<Generated, FrontendFields>` replaces fields with the frontend's own declaration, for example a status the schema types as `string` but the UI narrows to a union.
- `WithOptional<Generated, Keys>` keeps server-defaulted fields optional in request bodies and in fixtures.
- `WithRequired<Generated, Keys>` keeps list fields the server always sends required.

`src/lib/api/generated/schema.test.ts` checks that every other field still matches the generated schema.

### Public SDK types (R09-07)

`sdk/typescript/` (`@rudix/api-types`) holds TypeScript types for integrators, generated from the public document `docs/api/openapi.public.json` with the installed `openapi-typescript`; they are never edited by hand and have no runtime code.

```bash
# After the backend exported the public document (backend/README.md, "OpenAPI schema export")
node scripts/generate-sdk-types.mjs          # writes sdk/typescript/src/schema.d.ts and the package version
node scripts/generate-sdk-types.mjs --check  # CI: exits 1 when the types or the version are stale
```

The package version follows `backend/pyproject.toml`. The package is `private` and nothing publishes it; publishing to a registry is an operator step (docs/29).

## Testing

### Coverage

```bash
npm run test:coverage   # vitest run --coverage; prints a summary, fails below the thresholds
```

`vitest.config.ts` configures V8 coverage over `src/**`, excluding generated API types, test files and helpers (`src/test/**`, `__tests__/`, `tests/`, `*.test.*`, `*.spec.*`), e2e folders, stories, and `.d.ts` files. Reports: `text-summary` on the console and `coverage/coverage-summary.json` (git-ignored). `coverage.thresholds` holds the measured figures rounded down to one decimal (when set: lines 64.8, functions 58.0, branches 57.6, statements 63.8). The `frontend` CI job runs `npm run test:coverage`, so a drop below a threshold fails CI. Raise the thresholds when coverage rises. Never lower them without a reason in the merge request.

Shared test harness and fixtures:

- `src/test/render.tsx`
  - `createTestQueryClient()` and `renderWithProviders()` for reusable TanStack Query + auth session setup.
- `src/test/navigation.ts`
  - reusable Next.js App Router mocks (`useRouter`, `usePathname`, `useSearchParams`) for component tests.
- `src/test/msw/fixtures.ts`
  - stable API fixture payloads for documents, chat, evaluations, pipeline, health, and admin usage.
- `src/test/msw/handlers.ts`
  - reusable MSW handlers built from the shared fixtures.
- `src/test/msw/server.ts`
  - `createMockApiServer()` utility for test-local MSW server lifecycle.

Playwright smoke coverage:

- `playwright.config.ts` runs the app with test-safe auth defaults.
- `e2e/smoke.spec.ts` covers:
  - login + protected-route redirect flow
  - dashboard load
  - documents load
  - chat load
- e2e API calls are intercepted in-browser, so tests do not require a running backend.
- Defaults:
  - `PLAYWRIGHT_FRONTEND_PORT=3101`
  - uses system Chrome channel by default for local runs
  - automatically uses bundled Playwright Chromium in CI
  - set `PLAYWRIGHT_USE_BUNDLED_BROWSER=true` to use Playwright-managed browser binaries instead
  - set `PLAYWRIGHT_FRONTEND_PORT` to a free port if another local app is already bound

CI-ready commands:

```bash
npm run typecheck
npm run lint
npm run test
npm run test:e2e
```

### Integration E2E

`npm run test:e2e:integration` runs `e2e-integration/critical-path.spec.ts` with
`playwright.integration.config.ts` against the real backend: it logs in, uploads
`e2e-integration/fixtures/rudix-e2e.txt`, waits until the document shows `indexed` (up to
120 s), asks about the fact in chat, and checks that the answer cites `rudix-e2e.txt`. No API is
mocked. The model is the deterministic, test-only stub in `ci/stubs/llm_stub.py`. Without
`RUDIX_E2E_INTEGRATION=1` the suite is reported as skipped and no web server starts. The default
`npm run test:e2e` (testDir `./e2e`) does not pick these files up.

Run it locally (from the repository root; uses ports 8000 and 3200):

```bash
# 1. Write .env.ci.integration with the keys from the e2e-integration.yml step
#    "Create integration env file" (CORS_ORIGINS=http://127.0.0.1:3200).
docker build --target api -t rudix-local-api:e2e backend
docker build --target worker -t rudix-local-worker:e2e backend
COMPOSE="docker compose -f deploy/compose/docker-compose.integration.yml \
  -f deploy/compose/docker-compose.integration-stub.yml --env-file .env.ci.integration"
$COMPOSE up -d
$COMPOSE run --rm migrate
$COMPOSE run --rm --no-deps -e BOOTSTRAP_ADMIN_EMAIL=e2e@example.com \
  -e BOOTSTRAP_ADMIN_PASSWORD='<choose one>' api python scripts/bootstrap_admin.py

# 2. Build and start the frontend on :3200, then run the suite.
cd frontend
RUDIX_E2E_INTEGRATION=1 RUDIX_E2E_EMAIL=e2e@example.com RUDIX_E2E_PASSWORD='<same>' \
  npm run test:e2e:integration

# 3. Tear down.
cd .. && $COMPOSE down -v
```

| Variable                                | Default                        | Purpose                                                                                 |
| --------------------------------------- | ------------------------------ | --------------------------------------------------------------------------------------- |
| `RUDIX_E2E_INTEGRATION`                 | unset                          | `1` runs the suite; anything else skips it                                              |
| `RUDIX_E2E_EMAIL`, `RUDIX_E2E_PASSWORD` | none                           | real login for the bootstrapped admin                                                   |
| `RUDIX_E2E_APP_URL`                     | `http://127.0.0.1:3200`        | frontend base URL                                                                       |
| `RUDIX_E2E_API_URL`                     | `http://localhost:8000/api/v1` | `NEXT_PUBLIC_API_URL` for the build                                                     |
| `RUDIX_E2E_SKIP_WEBSERVER`              | unset                          | set to reuse a frontend you already started                                             |
| `RUDIX_E2E_EMAIL_CAPTURE_DIR`           | unset                          | host directory of the capture mail overlay; `account-recovery.spec.ts` skips without it |

The config runs `npm run build && npm run start -- -p 3200` with `NEXT_PUBLIC_AUTH_PROVIDER=app`
and every dev-only auth fallback variable empty or `false`, so a local `.env.local` cannot
switch the fallback on. `next start` prints a warning about `output: "standalone"` and then
serves the build normally. The run overwrites `.next`. On failure, the report attaches
`request-ids.json` with the `X-Request-ID` of failed API calls and any request IDs shown in the
UI. It never records bodies or tokens. The overlay sets `MALWARE_SCAN_ENABLED=false`, because the
integration stack has no ClamAV. CI runs the same flow in `.github/workflows/e2e-integration.yml`.

## Responsive / Supported Viewports

Rudix targets the following viewport baseline:

| Tier         | Width          | Example device                            |
| ------------ | -------------- | ----------------------------------------- |
| Mobile       | 375 px and up  | iPhone SE / 13 mini                       |
| Tablet       | 768 px and up  | iPad portrait                             |
| Desktop      | 1024 px and up | Laptop                                    |
| Wide desktop | 1280 px and up | Full AppShell with sidebar + chat history |

Key responsive behaviours:

- **Mobile (< 640 px)**: the global search bar collapses to a search icon; the desktop sidebar is replaced by a "Menu" drawer; the onboarding checklist is clamped to the screen width.
- **Tablet (< 1024 px)**: the desktop sidebar is hidden; the search bar is shown.
- **Chat page**: the session-history sidebar is only rendered at ≥ 1280 px (`xl:`); session controls (new chat, search) are always in the chat header.
- **Tables**: all data tables are wrapped in `overflow-x-auto` so they scroll horizontally rather than clipping on narrow screens.
- **Public pages**: marketing/landing pages are responsive from 375 px upward using standard `sm:` / `md:` / `lg:` Tailwind breakpoints.

WebSocket chat specs (`e2e/chat-ws-*.spec.ts`) run in the `chromium-chat-ws` Playwright project against a second dev server on `PLAYWRIGHT_WS_FRONTEND_PORT` (default `3102`) started with `NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED=true` and `NEXT_DIST_DIR=.next-e2e-ws` (NEXT_PUBLIC values are inlined at compile time); every other spec runs unchanged in the `chromium` project. `e2e/chat-ws-resume.spec.ts` serves the socket with `page.routeWebSocket`, drops it mid-stream and checks the resume.

Responsive Playwright tests are in `e2e/responsive.spec.ts` and cover mobile, tablet, and desktop viewports for the main shell, chat, and public landing page.

## Notes

- `@radix-ui/react-dialog` and `@radix-ui/react-slot` were removed because they are not used in the current code.
- Typed frontend API clients are in `src/lib/api/*`. Request/response types are derived from the generated schema at `src/lib/api/generated/schema.d.ts`.
- Shared request handling includes bearer token and organization header injection from local session (when available), normalized API errors, and safe retry behavior for transient query failures.
- Shared UI state primitives are in `src/components/states/*` (`LoadingState`, `EmptyState`, `ErrorState`, `ForbiddenState`, `RateLimitState`, `RetryAction`) with safe trace/request ID rendering.
- TanStack Query defaults and mutation invalidation helpers are in `src/lib/api/query.ts`.
- Pipeline fallback graph/data remain in `src/lib/pipeline.ts`.

### Chat WebSocket authentication

- On every connect, `ChatWSClient` awaits `getAuthParam()` and opens `/chat/ws?ticket=…`.
  `resolveChatWsAuthParam()` in `src/lib/chat-ws-auth.ts` calls `createChatWsTicket()`
  (`POST /chat/ws-ticket`), which sends `X-Organization-Id`, so the ticket is bound to the
  active workspace. Tickets are single use and are never cached; a reconnect fetches a new one.
- Ticket only (0.5.0, R05-13): the legacy `?token=` fallback is removed. Every ticket failure,
  including a backend without the ticket endpoint (`404`/`405`), `503`, `429` or a network error,
  puts the client in the error state and the chat page shows
  `chat.page.wsErrors.wsTicketUnavailable`.
- Commands sent while the ticket is being fetched are queued and flushed when the socket opens.
