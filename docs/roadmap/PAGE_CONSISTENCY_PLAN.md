# One way of working on every page: plan

- `Status`: In progress (branch `feat/ui-consistency`)
- `Builds on`: [../adr/0001-chat-first-white-app-ui.md](../adr/0001-chat-first-white-app-ui.md) and
  [APP_UI_REDESIGN_PLAN.md](./APP_UI_REDESIGN_PLAN.md)

The redesign gave most pages the white, minimal look. This plan finishes the rest and adds what was
missing: pages that do similar work must also *work* the same way. Someone who can use one list page
can use all of them.

## 1. Where we stand

Measured on `develop` at `807f968f` with `node scripts/check-app-colors.mjs --list`: 1,109 hard-coded
colours are left in 19 files, 1,075 of them in 13 files of the evaluation area.

| Area | State | What is wrong |
|---|---|---|
| Evaluations start page | Old design | 1,460 lines and one page for six jobs. It shows a trend line and "Stable" beside "N/A", and a fixed countdown (always 3 h 24 min) to a scheduled run that does not exist |
| Evaluation dialogs, dataset builder, comparison, quality gates, A/B tests | Old design | Own buttons, tables, dialogs and colours; many expert settings are visible at once |
| Run pages (1.8.0) | New look, own parts | `run-center/ui.tsx` repeats the shared table, page and button |
| AI Protect | New look, own parts | `protect/ui.tsx` does the same |
| Pipeline | Partly new | Opens with a sample run that looks real, and asks for a run ID nobody knows |
| Admin overview | New | Small flaws: change text wraps, and "Questions answered" says "after the first question" beside a number of questions |
| Other pages | New | Check against section 2 |

## 2. The standard

### 2.1 Four kinds of page

Every page is one of these, built from `components/templates` and `components/ui`. A page that seems
to need two kinds is two pages, or a list with a drawer.

| Kind | Answers | Layout, top to bottom |
|---|---|---|
| **List** | "What do I have?" | Title and one line; one primary button; search and at most 3 filters in one row; table; paging |
| **Detail** | "What about this one?" | Back link; name and status; at most 4 facts; tabs; one primary button, the rest in a menu |
| **Form** | "Change this" | Title; at most 5 visible fields with defaults; "Advanced" closed; Save at the end |
| **Dashboard** | "How is it going?" | What needs attention; at most 5 numbers; at most 4 charts; links to the lists |

### 2.2 Rules

1. **One main action.** One filled button per page, always top right, named by its result ("Check
   quality", not "Submit"). Destructive actions sit in the row or page menu and ask first.
2. **A row opens the thing.** The name is a link. No separate "View" button.
3. **Create is short.** Creating asks only for what has no sensible default, in a dialog with at most
   three fields. More than that is a form page.
4. **Defaults first.** Expert settings are under "Advanced", closed, and say what the default is.
5. **No raw data entry.** No JSON fields, no typing of IDs: a picker or a list.
6. **No invented values.** Without data a tile says "No data yet" and what would create it. No sample
   data on a real page. No trend without two real points.
7. **Five states**, from `SectionState` only: loading, empty (with the next step as a button), error
   (with retry), no permission, rate limited. No raw error or schema text.
8. **Plain words.** "Correct source found" instead of "Hit rate @ 10". The technical name is in the
   help text of the number.
9. **The address keeps the view.** Tab, filter, search and page are in the URL.
10. **Works for everyone**: six languages, right to left, keyboard, screen reader, from 360 px.
11. **Colours only from tokens.** The colour check has no exceptions for application pages at the end
    of this plan.

### 2.3 Shared parts

One implementation each, all existing in `components/ui`: page header, table with toolbar and paging,
tabs, drawer, dialog, confirm dialog, field, select, switch, badge, stat tile, chart frame, section
state. `run-center/ui.tsx` and `protect/ui.tsx` become thin uses of these or disappear. A missing
feature is added to the shared part, never copied.

## 3. Evaluations

### 3.1 What people come to do

1. "Are our answers still good?" (admin, reviewer): one number, better or worse than last time.
2. "What went wrong?": the failed questions, with answer, sources and reason.
3. "Did my change help?": compare two runs.
4. "Keep an eye on it": check every week, warn me when it gets worse.
5. "Add questions that matter to us": type, import, or take them from chat feedback.

### 3.2 Pages

| Page | Kind | Content |
|---|---|---|
| `/evaluations` | List | Question sets: name, questions, last result, change to the run before, last checked, schedule. Primary: **Check quality**. New set beside the search |
| `/evaluations/sets/[setId]` | Detail | Tabs **Questions**, **Runs**, **Pass marks**. Primary: **Check quality** with this set chosen. Menu: rename, duplicate, publish, export, delete |
| `/evaluations/runs` | List | All runs |
| `/evaluations/runs/[runId]` | Detail | Result first: passed share, change, failed questions on top; tabs Questions, Numbers, Settings |
| `/evaluations/runs/[runId]/compare` | Detail | Better, worse, same; the worse ones first |
| `/evaluations/schedules` | List | Schedules |
| `/evaluations/calibration` | List | Checking the automatic judge against people; linked from Runs under "More" |
| `/evaluations/ab-tests` | List, detail | Same parts |

Tabs of the Quality area: **Question sets, Runs, Schedules, A/B tests, Pipeline**.

```text
Quality / Question sets                                      [ Check quality ]
Ask a fixed set of questions and see if the answers are still right.

[ Search sets          ]                                          [ New set ]
Name                 Questions   Last result    Change     Last checked
HR handbook          42          93% passed     +4         2 days ago
Contracts            18          71% passed     -9         today
Support              7           Not checked yet
```

```text
< Question sets
Contracts      Published                                     [ Check quality ] [...]
18 questions   71% passed   -9 since last time   checked today
[ Questions | Runs | Pass marks ]
```

**Check quality** is a dialog: which set (chosen already when opened from a set) and Start. The cost
estimate is shown before Start. "Advanced" holds model, number of passages, reranking, documents,
chunking and cost limit, each with its default. Entering metric options as JSON goes; the pass marks
replace it.

### 3.3 Both run engines

`FEATURE_ENABLE_EVALUATION_RUN_ENGINE_V2` is off by default. The pages must work with it on and off:
the server's answer decides what is shown. A feature that needs it is not shown when it is off,
instead of failing.

### 3.4 Nothing gets lost

Every action of the old page is listed with its new place in the change description: create set, add,
edit, remove, import and export questions, validate, publish, duplicate, feedback to questions, start,
filter results, review, compare, quality gates, model, chunking and language comparison. Old
addresses (`?runId=`) still lead to the run.

## 4. Other pages

| Page | Change |
|---|---|
| Pipeline | The server has no list of runs, only `GET /runs/resolve` from a document or an answer. So the page starts with a picker for a document or a recent question and then shows its steps. No sample data, no typing of run IDs |
| Admin overview | Change text on one line; a tile without data is honest about the reason; the same period in all blocks |
| AI Protect | Shared parts; same place for filters and the main button |
| Reports, insights | Same period picker, same tiles; a number appears on one page only and others link to it |
| Admin lists (people, keys, webhooks, limits, features, incidents) | Compare with 2.1 and 2.2, fix differences |
| Dialogs, menus, toasts, cookie banner, sign-in helpers | Shared overlay and buttons |
| Error, not found, loading, no permission pages | Same calm layout with one way forward |
| Mobile | Menu, tables and dialogs at 360 px |

## 5. Work packages

| Package | Content | Depends on |
|---|---|---|
| PC-01 | This plan; page capture of all routes as a baseline | - |
| PC-02 | Evaluation pages (section 3) | PC-01 |
| PC-03 | Shared parts for run pages and AI Protect; pipeline | PC-01 |
| PC-04 | Admin overview, lists, reports, remaining differences | PC-01 |
| PC-05 | Colour baseline to zero, languages, right to left, mobile, accessibility, bundle budgets, new capture | all |

## 6. Done when

- `check-app-colors` reports no hard-coded colour in application pages and the baseline file is empty.
- Every signed-in route was opened in a browser with data, without data and with an error, on a wide
  and a narrow screen, and matches its kind in 2.1.
- No page shows a value that does not come from the server.
- Types, lint, unit tests at 100% coverage, accessibility checks, end-to-end tests and bundle budgets
  pass.

## 7. Not part of this plan

A dark theme, a new component library, and changes to what the server measures.

## 8. Page check

Every signed-in route against 2.1 and 2.2, read in the code on 2026-12-27. "Filters" means that search,
filters and paging moved into the address (rule 9). Evaluations are covered by section 3; the graph,
the citation viewer and the connector setup are changed on their own branches. The browser check of
section 6 is still open.

| Page | Kind | What was different | Result |
|---|---|---|---|
| Chat | Own | Share dialogs asked for user IDs; four own dialogs | Shared dialogs, people by name |
| Shared chat, shared answer | Detail | Own header, no heading, warning tone for a hint | Shared header and buttons |
| Documents | List | Upload dialog with own parts and English texts | Shared dialog, six languages |
| Document | Detail | Owner and reviewer were typed IDs | Picked by name |
| Collections, saved answers | List | Capitals in "New Collection" | Fixed |
| Graph, entity | Own | Not part of this check | - |
| Connectors, connection, setup | List, detail, form | Nothing | - |
| Agent tasks, task steps | List, detail | Nothing | - |
| Processing steps | Detail | Sample run, typed run ID | Rebuilt |
| Insights overview | Dashboard | Nothing | - |
| Reports and sections | Dashboard | Several periods, repeated numbers | One period, each number once |
| Profile | Form | Nothing | - |
| Admin overview | Dashboard | Wrapped change text, wrong reasons for empty tiles | Fixed |
| Members | List | Filters | Fixed |
| Roles and access | List | Rules needed IDs; filters | Picked by name, fixed |
| Access checker | Form | Typed IDs | Picked by name |
| Sign-in (SSO) | Form | Edit and remove at the bottom | Top right |
| Security overview, security policy, data and export | Dashboard, form | Nothing (deletion list: filters) | Fixed |
| Audit log | List | IDs instead of names, two export buttons, filters | Names, one menu, fixed |
| Models | List | Filter of the change list | Fixed |
| Answer settings, agents and tools | Form, list | Filters | Fixed |
| Slack and Teams | List | People as IDs | Picked by name |
| API keys | List | Filter | Fixed |
| Service accounts, webhooks | List | Nothing | - |
| Usage and cost | Dashboard | People chart repeated from Adoption; filters | Link instead, fixed |
| Adoption, answer quality, graph health | Dashboard | Filters, own period pickers | Fixed |
| Feedback | List | Typed IDs, filters | Picked by name, fixed |
| Safety tests | List | Filters | Fixed |
| Organization, defaults, email, features, limits | Form, list | Filters | Fixed |
| Billing | Detail | Numbers repeated from Usage | Links |
| Source health, memory, metadata, processing, verified answers | List | Filters | Fixed |
| System health | Dashboard | Own period picker, averages without a base | Fixed |
| Incidents, search index | List | Filters | Fixed |
| Troubleshooting | Form | Typed IDs | Picked by name |
| AI Protect (9 pages) | All | Own table, form and page parts | Shared parts, filters |
| No access | State | "Forbidden", "Rudix Access Control" | Plain words, one way on |
| Not found (in the app) | State | Public marketing page inside the app | Calm page with a link to the chat |
| Page error | State | "A runtime error interrupted rendering" | Plain words |
| Loading | State | Nothing | - |
| Cookie banner and settings | Dialog | Own colours; refusing looked weaker than accepting | Tokens, equal buttons |
| Invitation, password reset, e-mail check | Form | Text field fixed to the left in Arabic and Persian | Fixed |

Not changed on purpose: the source picker of the chat and the trust panel keep their own dialogs (they
are wider than the shared one, use the tokens and already hold the focus), and the evaluation area keeps
its 1,075 hard-coded colours until section 3 is merged.
