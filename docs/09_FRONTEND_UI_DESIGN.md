# 09 - Frontend UI Design

Frontend stack:

```text
Next.js + React + Tailwind CSS + Recharts
```

## Main pages

Generated list with access, purpose and component of every route:
[roadmap/V1_6_0_UI_INVENTORY.md](./roadmap/V1_6_0_UI_INVENTORY.md) (`npm run inventory:routes`).

Rendering note (R07-01): public pages live under `app/[locale]` and are prerendered per
locale; signed-in pages live under `app/(app)` and keep the locale in the `NEXT_LOCALE`
cookie. The two groups have separate root layouts, so moving between them (for example
from `/en/login` to `/chat`) is a full page load. See `frontend/README.md`,
"Rendering and locales".

## Layout and navigation (UI-02)

```text
User area                          Admin console (/admin)
------------------------------     ------------------------------
New chat                           Back to chat
Chat                               Find a setting (with synonyms)
Connectors                         Overview
  up to five sources with status   People
  Show all, Add, Manage            Sources
Library                            AI and answers
Saved answers                      Insights
Automations (with its flag)        Security
Agent tasks                        Developers
Insights                           Organization
Quality                            System
Recent chats (search, rename,
  share, delete)
Getting started, Admin console,
Help, organization
```

`src/lib/navigation/definition.ts` describes each page once: key, area, group, address, icon,
access and, when needed, `shownTo`, `flag`, `optIn` (listed only once the flag is known to be on)
or `hidden`. The sidebars, section tabs, command
palette, breadcrumbs and route guard all read it. Names, one-line purposes and synonyms are the
messages `nav.items.<key>`; tabs of a page are `nav.tabs.<key>.<tab>`. An entry a person may not
open is not shown at all, and a narrow role (security or billing administrator) gets the console
with only its own pages.

To add a page: an entry in the definition, its messages in the six locales, the route file,
then `npm run inventory:routes`. `definition.test.ts` lists every access change against the
routes before UI-02; extend that list on purpose, never to silence the test.

A page that moves gets a line in `config/route-redirects.mjs`; the query string is passed on.
A signed-in person lands on `/chat` unless their `landing_page` preference says otherwise
(`src/lib/navigation/landing.ts`).

Connected sources come from one query (`src/lib/queries/available-sources.ts`), shared by the
sidebar, `/connectors` and the chat scope and kept for five minutes without polling. A source
links to `/chat?connection_id=<id>`, which scopes the chat to it.

## Application components (UI-01)

Decision: [adr/0001-chat-first-white-app-ui.md](./adr/0001-chat-first-white-app-ui.md). Every
screen of the signed-in app is built from `src/components/ui` (parts) and
`src/components/templates` (pages). `npm run dev`, then `/dev/components`, shows all of them; the
page answers 404 in every other build.

**Colours** come from the `--app-*` tokens in `src/app/app-theme.css`, named by role, through
Tailwind: `bg-app-surface`, `bg-app-subtle`, `text-app-ink`, `text-app-ink-muted`,
`border-app-border`, `text-app-accent`, `bg-app-danger-soft` and so on; `app-focus` is the focus
ring. The signed-in app is light only (`data-app-theme="light"` on `<html>`), whatever the system
prefers. `npm run colors:check` (also a unit test) fails when a file gains a hex value or a
Tailwind palette class. After converting a page run `npm run colors:check -- --write` to lower
`config/app-color-baseline.json`; it can only shrink. Public, legal and account pages keep their
own theme and are not scanned.

| Part | Use |
|---|---|
| `Button`, `IconButton` | `variant` primary, secondary, ghost, danger; `size` sm, md; `icon`, `loading`, `href` for links. One primary button per page |
| `Field` with `Input`, `Select`, `Textarea` | Label, `hint`, `error`, `required`; the control picks up id and ARIA by itself |
| `Checkbox`, `Switch`, `FormSection` | A checkbox belongs to a saved form, a switch applies at once |
| `Badge`, `StatusBadge` | A status always has its word: `<StatusBadge tone="success" label={t("ready")} />` |
| `PageHeader` | The only `<h1>`; `description`, `status`, `actions`, `back`. The templates render it |
| `Tabs` | Active tab in the URL (`?tab=`); the content of other tabs is not mounted |
| `DataTable` | Search, filter chips, sorting, column choice, bulk bar, paging (`pages` or `more`), row opens a drawer, all states; `hideOnPhone` leaves a column out on narrow screens |
| `Dialog`, `Drawer`, `ConfirmDialog`, `Popover` | Focus trap, Escape, focus returns. `typeToConfirm` for important deletions |
| `StatTile` | `value: null` shows "No data yet" and `emptyHint`; never pass an invented 0 |
| `ChartFrame` | `kind` line or bar, up to five series, a one-sentence `summary`, table view; Recharts loads on demand |
| `SectionState` | Picks loading, error, network, rate limit, forbidden, empty or content for one section |

| Template | For | Own props besides the header's |
|---|---|---|
| `DashboardTemplate` | Numbers and charts | `attention`, `stats` (up to 5), `charts` (up to 4), `children` |
| `ListTemplate` | A table | `summary`, `children`, `overlay` (drawer, dialogs) |
| `DetailTemplate` | One thing | `facts`, `tabs`, `children` |
| `FormTemplate` | Settings | `onSubmit`, `isDirty`, `isSaving`, `onDiscard`, `error`, `history` |

```tsx
export function MembersPage() {
  const t = useTranslations("adminTeam");
  const members = useQuery(membersQuery);
  const [opened, setOpened] = useState<Member | null>(null);
  return (
    <ListTemplate
      title={t("title")}
      description={t("purpose")}
      actions={<Button variant="primary">{t("invite")}</Button>}
      overlay={<MemberDrawer member={opened} onClose={() => setOpened(null)} />}
    >
      <DataTable
        label={t("title")}
        columns={columns}
        rows={members.data?.items ?? []}
        rowId={(member) => member.id}
        rowLabel={(member) => member.name}
        onRowOpen={setOpened}
        isLoading={members.isPending}
        error={members.error}
        onRetry={() => void members.refetch()}
      />
    </ListTemplate>
  );
}
```

Pass `columns`, `rowId` and `rowLabel` from module scope or `useMemo`, so the table does not sort
again on every render.

Rules for pages (UI-03 to UI-08):

- One job per page and one primary button. Put a page in a template; the template draws the only
  `<h1>`, so remove old hero cards, eyebrows and second headings.
- In a tabbed admin page (`components/admin/console/*`) the tab shell already has the heading:
  the content starts with its section, without another title.
- Name and purpose come from `nav.items.<key>`; do not write them a second time.
- White surface, borders instead of shadows, no tinted page background, no gradients.
- Import parts from their file (`@/components/ui/Button`) in code that every page loads.
- Point links at the new addresses. The redirects are a safety net for one release.
- Every status is a word plus an icon, never a colour alone.

## Overview pages

`/insights` is for everyone: own questions and chats, documents, what needs work, recent chats.

`/admin` is for administrators, in this order:

1. Needs attention: only what the role may read and act on.
2. Five figures with the change against the previous period, each linked to its page.
3. Four charts: questions, active people, cost, answered share.
4. Questions without an answer, then links to the common tasks.

Rules:

- One period (`?period=`) for the whole page.
- A failed request affects only its own part of the page.
- Never show a zero for a missing value: say "No data yet".

## Documents page

- One table, name first: name (with collections and tags), status, source, updated, and a
  row menu. Freshness and quality are named in the status column only when they are a
  problem. A phone shows name, status and the menu.
- "Upload document" is the one primary button, and files can be dropped anywhere on the
  page. An empty library shows a large upload area instead of filters and table.
- Search and status are in sight; type, freshness, quality and sort are behind "Filters".
- Selecting rows shows the bulk actions above the table.
- "Inspect" opens a drawer with facts and chunk previews. "Re-index all" is in the page
  menu and asks for confirmation.

## Document detail page

- Facts under the title: status, type, pages, chunks, updated. A document that is not fresh
  says so in one line.
- "Ask in Chat" is the primary button (indexed documents only), "Download original file"
  the second; the menu holds pipeline link, copy id or checksum, re-index and delete.
- Tabs: overview (file summary, language, diagnostics, lifecycle timeline), chunks, quality,
  metadata, versions, related documents, errors.

Shared small parts for lists and details are in `components/documents`: `StatusText` (a
state in words, a dot only for a problem), `RelativeDate` (full date on hover) and
`MenuItem` (one entry of an actions menu in a `Popover`).

## Collections page

- One table: name (with "Filled by rules" and the description), documents, access, owner,
  updated, and a menu with details, ask in chat, edit and delete.
- Search and access are in sight, the sort order is behind "Filters".
- The name opens a drawer with facts, rules, access policy and documents. Adding documents,
  removing one and deleting a collection open a dialog; the last two ask first.
- The rule builder and the policy editor use the shared form parts and `collections.rules`.

## Knowledge graph pages

- `/graph` has two tabs, entities and relationships. Lists follow the filters shortly after
  the last change; there is no apply button. The type filter shows the number per type.
- `/graph/entities/[entityId]` shows type, confidence, status and last change, then a tab
  each for relationships, evidence, documents, related entities and aliases.

## Saved answers and verified answers

- `/knowledge` lists published answers: title and question per row, opened in place with the
  answer, its sources, tags and dates. Viewers read; members and up can write a new answer.
- `/admin/sources/verified-answers` has the tabs needs review, all answers, outdated and
  deprecated. The next step (submit, approve, publish) is a button; duplicate, deprecate,
  restore and archive are in the menu and ask first. Rejecting asks for a reason.
- What a role may do is in `verified-answers-format.ts` and follows the role checks of the API.

## Connector pages

- `/connectors` lists the sources a person may ask in. `/admin/sources/connectors` manages them:
  one table (name with provider and account, status, documents, last sync, menu) and below it
  "Add a source", the providers of this server. Deleting asks first.
- `/connectors/[connectionId]` shows sync status, documents, last and next sync and the schedule
  under the title. "Sync now" is the primary button; reconnecting, reading everything again and
  disconnecting are in the menu, the last two ask first.
- Its tabs: sync (progress, "Stop sync", log of the sync that runs, schedules, recent syncs with
  their errors), conflicts (count of open ones) and permissions (review and credentials). While
  the permissions are not confirmed, one line above the tabs says so and links to the review.
- Schedules can be added, changed, switched off and removed. The API knows intervals from 5
  minutes to one week, no time of day, and cannot change an interval: a changed schedule is a new
  one that replaces the old one and reads the source once in full. Removed schedules (status
  `disabled`) stay in a closed list and can be used again. Nothing can be switched on while the
  permissions are not confirmed.
- `/connectors/new/[providerKey]` has one button: sign in. It asks for an address only when the
  sign-in needs one, and for a name only when the source is connected already. The one-time
  preparation at the provider is a closed guide below; it is open while the server has no app
  credentials for the source, and the button is off until then.
- After signing in, `/connectors/[connectionId]` shows only the setup until it is finished: the list
  to pick from (search, "Show more"), closed advanced settings, the warnings, and "Start syncing".
  Later the same form is the tab "Settings".

## Automations

- `/automations` opens on "What's new": what the automations found, new ones marked. Somebody
  without automations sees the start instead: one sentence, or five ready-made automations.
- The card asks what, when and where and says the plan and the cost in words. "Show preview" makes
  a real result; then "Turn on". E-mail, language, end date and price limit are under "More options".
- A result shows summary or answer with its sources, lists of documents or dates, and says when a
  part is hidden or nothing was new. From there: useful or not, "Ask a follow-up", the automation.
- An automation shows what was chosen, the next time, why it is paused or needs attention, and its
  results. Actions: run now, pause or turn on, edit, delete.
- Below an answer in the chat, "Repeat this question" opens the same card.
- `/admin/ai/automations`: results and cost of the month, switches, budget, all automations by name
  and owner. An admin can pause one, and take over one whose owner is gone.

## Agent tasks

- `/workspace/agent` starts with what waits for a decision (approve, request changes, reject,
  comment), then the recent tasks next to the open one. A phone shows the list first.
- A task shows its state, open approvals and result before the tabs: steps (with tokens and
  cost), tool calls and policy. Rows open to show inputs and outputs.
- A running task lists all its steps, also those still to come. A failed one offers "Try again"
  and goes on at the step that failed.
- The result is a report with sections. A number behind a statement opens its source. The page
  says which documents were read, and how many documents or statements were left out. The
  report can be copied or downloaded as Markdown with the same numbers.
- "New task" asks for the kind of task, what should be done, and the sources. Without chosen
  sources the page first offers the documents that fit, with the best ones ticked. Only ticked
  documents are read.
- `/workspace/agent/[runId]/trace` is the full record of a task, to export or to share with a
  link that expires.

## Chat page

Main design:

```text
Sidebar (all pages)   recent chats and connected sources
Center                messages, scope and composer
Right panel           citations and evidence, when opened
```

- A new chat shows a greeting and the composer in the middle. Below it: up to four questions from
  published verified answers; without any, nothing is shown.
- One bordered composer box: text, scope button, settings button, send or stop. Enter sends,
  Shift+Enter starts a new line. Scope and settings open towards the larger free space.
- Messages and composer share one column of 720 px. An answer is text without a card, followed by a
  numbered source list; only a source with a problem (stale, expired, archived) gets a dot.
- Copy, export and share of the whole chat are in the "Chat actions" menu next to its title.
- "Can I rely on this?" opens the trust panel as a drawer; it fills the screen on phones.
- A stopped answer offers "Ask again"; a failed one keeps the question and offers "Retry"; without
  a network the composer says so.

## Chat response UI

Display:

```text
Answer

Confidence: 0.87 High

Sources:
1. employee_policy.pdf - page 4
   "Employees are entitled to 20 paid leave days..."

2. hr_handbook.pdf - page 8
   "Leave requests must be approved..."
```

## Evaluation page

Features:

- List of question sets with the last result and the change to the check before.
- Add questions by hand, from a file or from chat feedback.
- "Check quality": one dialog with the cost before the start and a closed Advanced part.
- One check: the result first, then the questions that went wrong.
- Compare two checks, plan checks, set pass marks.

Metrics:

```text
Retrieval Hit Rate
Context Precision
Context Recall
Faithfulness
Answer Relevance
Citation Accuracy
Refusal Accuracy
Average Latency
Average Cost
```

## Processing steps (`/rag-pipeline`)

Purpose: show what happened to one document, question or quality test, and where it stopped.

- Start: a searchable list of documents and a list of the person's own recent questions. Nobody
  types the number of a run, and the page never shows sample data.
- Run: status, total time, and one table row per step with its status and duration. A running
  process refreshes itself every five seconds. A failed step is named above the table.
- Step: a drawer with times, the error, and closed sections with measurements, inputs, results,
  settings and log lines from `GET /pipeline/runs/{run_id}/nodes/{node_id}`.
- Links from documents, chat and evaluation runs keep working (`run_id`, `document_id`,
  `chat_message_id`, `evaluation_run_id`, `run_type`).

## React component structure

```text
frontend/src/
  app/(app)/            route files, thin
  lib/navigation/       the navigation definition, access rules, landing page
  components/
    ui/                 parts: buttons, fields, table, dialogs, charts
    templates/          dashboard, list, detail and form pages
    states/             loading, empty, error, forbidden, rate limit
    layout/shell/       sidebars, top bar, palette, recent chats, connected sources
    admin/console/      admin pages made of tabs
    <area>/             chat, documents, connectors, evaluations and so on
```

## API client example

```typescript
export async function askQuestion(payload: {
  chat_session_id?: string;
  question: string;
  document_ids?: string[];
  top_k?: number;
  rerank?: boolean;
}) {
  const response = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${await getAccessToken()}`
    },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    throw new Error("Failed to ask question");
  }

  return response.json();
}
```

## UX recommendations

1. Always show document processing status.
2. Disable chat until at least one document is indexed.
3. Show the file and the page (or section) of every citation; opening one shows the quoted
   passage marked in its text and, for a PDF, on its page. Say so when the exact place is
   not known; never mark a guess.
4. Show low-confidence warnings.
5. Show clear not-found answers.
6. Let users inspect retrieved chunks.
7. Let users choose documents for a query.
8. Add an admin/debug mode for retrieval inspection.
