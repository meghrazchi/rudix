# Shortcut

Read-only connector for one Shortcut workspace (provider key `shortcut`).

## What is synced

| Item | Document text |
|---|---|
| Story | Name, type, state, team, epic, iteration, owners, labels, deadline, description, checklist items (tasks), comments |
| Epic | Name, state, teams, objectives, owners, labels, deadline, description, comments with replies |
| Iteration | Name, dates, teams, labels, description |
| Objective | Name, state, teams, owners, categories, key results, description |

Attached files and linked files are **not** read: the API reference does not say how a file is
downloaded with a token. Story history and reactions are not read.

**Docs** are not read either. A Doc can be private or shared with a few people, and the API does not
say which. Opening the connection to all members would open such Docs too, so there is no setting
for them.

## Setup

1. In Shortcut, open **Settings > Account > API Tokens**
   (<https://app.shortcut.com/settings/account/api-tokens>) and create a token with **read-only**
   access for the workspace to sync. It starts with `sct_r_`.
2. Paste it in Rudix. Nothing else is required.

A token belongs to one workspace, so one connection reads one workspace.

Rudix refuses a token that may write: the sign-in field takes only `sct_r_` and `sct_ro_`
tokens, and each run asks `whoami` and stops unless the only scope is `read`. Shortcut offers
OAuth for its agents and its MCP server, not for this kind of integration, so there is no
"Sign in with Shortcut" and no account linking.

Use the token of a long-lived account: a token stops working when its owner leaves.

## Settings (all optional, under Advanced)

| Setting | Title | Default |
|---|---|---|
| `include_epics` | Include epics | on |
| `include_planning` | Include iterations and objectives | on |
| `include_archived` | Include archived items | on |

## Who can read

- **Stories, epics, iterations, objectives:** Shortcut has no private stories, epics, or
  objectives; everyone in a workspace sees them, observers too. Teams organize work and hide
  nothing. The readers are one group, the active people of the workspace: role owner, admin,
  member, or observer, not disabled, not an agent. It is never "public". A member whose role or
  state is missing gets nothing.
- Member addresses come from `email_address`. Shortcut's reference does not say that it is
  verified; an address opens documents only to the Rudix member it belongs to.
- A person who is disabled loses access at the next sync (the group is read again).

## Sync and deletions

- The connector uses the REST API **v4**, which Shortcut calls beta: "it may still change in
  backwards-incompatible ways". v3 was not used because its story search stops at 1,000 results
  and its lists are not paged.
- Every run lists everything with cursor pages of up to 100. Text is read by id, only for items
  whose listed data changed. A delta then asks for a full pass, so a deletion arrives with the
  second sync.
- Nothing is removed only because a list left it out: each missing item is read by id. It is removed
  after a 404, a 403 (the token works but may not read it any more), or when it is archived and
  archived items are off. A 404 counts only while the list of that kind still exists, so a changed
  address of the beta API removes nothing.
- A list that Shortcut refuses is left out and the others are synced. A run in which no list can be
  read fails and removes nothing.
- When records come without their `name`, or lists without `entities`, the API has changed: the run
  stops, is tried again later, and nothing stored is touched. A renamed text field other than the
  name would not be noticed.
- A token of another workspace gives other item ids: the items of the old workspace are removed.

## Limits

- Shortcut limits requests per token, per member, and writes per workspace; a `429` is waited
  out as `Retry-After` says. All integrations of one member share the member's limit. The first
  sync needs one to three requests per story, so a large workspace takes several runs.
- An answer over 30 MB is asked again in smaller pages.

## Not verified

- Whether Shortcut bumps the time of a story for every comment or checklist edit. The list shows
  the first comments and checklist items and their number, and a change there is noticed; an edit
  of a later one that leaves the time of the story unchanged would be missed until the story
  changes. The same holds for replies to epic comments, which the list does not show.
- Whether the comment list of an epic holds the replies. Missing replies are read per comment.
- The values of the member `role` field are not listed in the reference; other roles than the
  four of the help center get no access.
- The exact request limit per minute of v4 tokens (v3 documents 200).
- Terms: Shortcut's terms of service do not mention the API, storing, indexing, or AI use by a
  third party. Ask Shortcut before relying on that silence for regulated data.

## What the tests cannot prove

No real account was used. The answers, including the cursor and nested list shapes, follow the
published OpenAPI document; the behavior of the live service was not observed.

## Official pages

- <https://developer.shortcut.com/api/rest/v4> and
  <https://developer.shortcut.com/api/rest/v4/shortcut.openapi.json> (tokens, scopes, paging,
  limits, errors, endpoints)
- <https://www.shortcut.com/help/admin/user-roles/>
- <https://www.shortcut.com/help/admin/workspace-management/> (no private stories, epics, or
  objectives)
- <https://www.shortcut.com/help/docs/docs-overview/> (Doc permissions)
- <https://www.shortcut.com/help/admin/workspace-api-tokens/>
- <https://www.shortcut.com/release-notes/> (read-only tokens, 2026)
- <https://www.shortcut.com/terms/>
