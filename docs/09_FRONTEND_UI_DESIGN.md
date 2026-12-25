# 09 - Frontend UI Design

Frontend stack:

```text
Next.js + React + Tailwind CSS + React Flow + Recharts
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
Agent tasks                        Security
Insights                           Developers
Quality                            Organization
Recent chats (search, rename,      System
  share, delete)
Getting started, Admin console,
Help, organization
```

`src/lib/navigation/definition.ts` describes each page once: key, area, group, address, icon,
access and, when needed, `shownTo`, `flag` or `hidden`. The sidebars, section tabs, command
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
| `DataTable` | Search, filter chips, sorting, column choice, bulk bar, paging (`pages` or `more`), row opens a drawer, all states |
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

Features:

- Upload PDF/TXT/DOCX.
- Show upload progress.
- Show processing status.
- Show document list.
- Delete/re-index document.
- Filter by status.

Table columns:

```text
Filename
Type
Status
Pages
Chunks
Uploaded By
Created At
Actions
```

## Document detail page

Sections:

1. Metadata.
2. Processing status.
3. Extracted pages preview.
4. Chunks preview.
5. Qdrant vector status.
6. Related chat questions.

## Chat page

Main design:

```text
Sidebar (all pages)   recent chats and connected sources
Center                messages, scope and composer
Right panel           citations and evidence, when opened
```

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

- Create evaluation set.
- Add test questions.
- Run evaluation.
- View metric dashboard.
- Inspect failed examples.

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

## RAG pipeline explorer

Route:

```text
/rag-pipeline
```

Purpose:

Show the full RAG workflow as a clickable interactive diagram.

Use React Flow.

## RAG pipeline explorer diagram

```mermaid
flowchart TD
    Upload[Upload] --> Store[MinIO Storage]
    Store --> Extract[Extract Text]
    Extract --> Clean[Clean Text]
    Clean --> Chunk[Chunking]
    Chunk --> Embed[Embed Chunks]
    Embed --> Qdrant[Qdrant Vector Store]

    Query[User Query] --> QueryEmbed[Embed Query]
    QueryEmbed --> Retrieve[Retrieve Top-K]
    Qdrant --> Retrieve
    Retrieve --> Rerank[Rerank]
    Rerank --> Prompt[Prompt Builder]
    Prompt --> LLM[LLM Call]
    LLM --> Answer[Answer + Citations]
    Answer --> Eval[Evaluation]
```

## Pipeline node details

When user clicks a node, show a side panel.

### Upload node

Show:

- Filename.
- File size.
- File type.
- MinIO bucket.
- Object key.
- Upload timestamp.

### Extract node

Show:

- Extractor used.
- Number of pages.
- Character count.
- Failed pages.
- Extraction logs.

### Chunking node

Show:

- Chunking method.
- Chunk size.
- Overlap.
- Number of chunks.
- Average token count.

### Embedding node

Show:

- Embedding model.
- Number of chunks embedded.
- Token count.
- Cost estimate.
- Retry count.

### Qdrant node

Show:

- Collection name.
- Vector count.
- Payload fields.
- Index version.
- Search filters.

### Retrieve node

Show:

- Query.
- Top-k.
- Similarity scores.
- Retrieved chunks.

### Rerank node

Show:

- Reranker type.
- Before ranking.
- After ranking.
- Final selected chunks.

### Prompt node

Show:

- Prompt template.
- Context size.
- Included chunks.
- Safety rules.

### LLM node

Show:

- Model name.
- Latency.
- Input tokens.
- Output tokens.
- Cost.
- Raw response preview.

### Answer node

Show:

- Final answer.
- Citations.
- Confidence score.
- Not-found status.

### Evaluation node

Show:

- Retrieval score.
- Faithfulness.
- Citation accuracy.
- Answer relevance.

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
3. Show citation snippets beside the answer.
4. Show low-confidence warnings.
5. Show clear not-found answers.
6. Let users inspect retrieved chunks.
7. Let users choose documents for a query.
8. Add an admin/debug mode for retrieval inspection.
