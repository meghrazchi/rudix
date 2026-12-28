# monday.com Connector

Read-only sync of chosen monday.com boards. Provider key: `monday`. API version `2026-10`.

## What is synced

- Items (`record`) of the chosen boards: board, group, columns as readable text, subitems (name
  and columns), and updates (comments) with their replies.
- Workdocs (`wiki_page`): those in a doc or file column of a synced item, and docs chosen
  directly. The text is monday.com's own Markdown export.
- Files (`attachment`) of items, updates, and replies: PDF, DOCX, TXT by default; MD, CSV, and
  JSON when selected. Larger and empty files are skipped.

Not synced: archived and deleted items, comments and files of subitems, deeper levels of
subitems, item descriptions, updates of the board itself, and other column types that only hold
technical values (buttons, formulas, time tracking, automatic numbers and times). Mirror,
connected board, and dependency columns are left out because they show items of other boards,
which may have other readers. Of an item with very many comments the newest 2,000 are read.

## Setup at monday.com

1. In monday.com open your profile picture, then **Developers**: the
   [Developer Center](https://developer.monday.com/apps/docs/the-developer-center). Create an app.
2. On **OAuth & Permissions**, enable the scopes below and add the redirect URL
   `https://<your-domain>/api/v1/connectors/oauth/callback`. Use OAuth 2.1: from API version
   2027-04 on monday.com accepts no older tokens.
3. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `monday`.
4. In another monday.com account an administrator may have to approve or install the app first.

## Scopes

| Scope | Why |
|---|---|
| `boards:read` | Boards, items, columns, activity log |
| `updates:read` | Comments and replies |
| `docs:read` | Workdocs |
| `assets:read` | Files |
| `users:read` | Verified addresses of owners and subscribers |
| `teams:read` | Members of teams |
| `workspaces:read` | Whether a workspace is open or closed, and its members |
| `account:read`, `me:read` | The plan, which decides whether columns or items can be hidden |

## Settings

After signing in, an administrator picks boards and docs from a list and is done.

| Setting | Meaning |
|---|---|
| `board_ids` | The chosen boards and docs, at most 100 |
| `nothing_hidden` | Default off. Confirms that no column or item is hidden from board members; see Access |
| `include_updates`, `include_docs`, `include_files` | Default on |
| `file_types` | Default `pdf`, `docx`, `txt`; also `md`, `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25 |

## Access

Everything on a board has the readers of the board; a doc has those of the board entry that
monday.com keeps for it.

| Board | Readers in Rudix |
|---|---|
| Main (`public`), in the main workspace or an open workspace | Everybody in the monday.com account except guests, and owners and subscribers of the board |
| Main, in a closed workspace | Members of the workspace, owners and subscribers of the board, their teams |
| Private or shareable | Owners and subscribers of the board, their teams |
| Any board, when the plan can hide columns or items and `nothing_hidden` is off | Owners of the board only |
| Another kind of board or workspace, or an incomplete answer | Unknown: nobody |

- The API does not say which columns (Pro and Enterprise) or items (Enterprise) are hidden from
  some members. The connected account may see them, so Rudix cannot tell which text others may
  read. Only board owners always see everything. A trial, and a plan Rudix does not know, count
  as a plan that can hide them.
- Guests of the account cannot open a main board at monday.com. The connector asks for all people
  except guests, so a guest who also has an account in Rudix does not find those documents.
- Only active people count, and only addresses monday.com has confirmed are matched. Others
  can link their account (Profile, Linked accounts); that sign-in asks only for `me:read` and
  `account:read`, and it must be in the connected monday.com account.
- monday.com ends the whole permission of an account when a token is given back. Rudix therefore
  offers no link to owners, admins, and people who made or last
  signed in a connection of this provider, and does not link an account that a connection of the
  organization uses. Use a dedicated account for the connection, also when several organizations share
  a deployment: a second sign-in with the same account can end it.
- Team and workspace members are read again at the end of every run.

## Sync and deletions

- The full pass reads the boards one after the other (`items_page`, at most 50 items a page).
  Its page cursors work for 60 minutes. After a longer break the board starts again;
  unchanged items are not downloaded or embedded a second time.
- Later runs ask once per board for items by "last updated", new comments and replies (they do
  not change that time), and the activity log, which names removed and moved items. Docs are
  compared by their time of change.
- When at least 20 docs and at least half of them are missing at once, a change run removes none
  and a full pass follows, which checks twice before it removes that much.
- A renamed board, group, or column, and changed readers write the board again.
- A full pass is asked for when changes cannot show everything: an archived or deleted group, a
  removal without an item id, 1,000 or more log entries, a break of more than six days, or an
  archived board.
- Only a full pass notices: a deleted comment, an edit of a comment older than the 100 newest of
  its board, and a change of a subitem that monday.com does not log on the main board.
- A chosen board that is missing stops the run, so a lost permission never empties the index.
  An archived or deleted board is removed.
- The cursor holds ids, times, and short hashes. No names, no people, no text.

## Limits

- monday.com counts calls per day: 200 on Free, 1,000 on Basic and Standard, 10,000 on Pro,
  25,000 on Enterprise, shared by all apps of the account. A quiet run costs one call, plus one
  per board, plus one per 25 docs. On a small plan choose few boards and a longer interval.
- A full pass costs about one call per 50 items, one per doc, and two per file. Items with 25 or
  more comments cost at least one more.
- At a limit the run waits as long as monday.com asks (`retry_in_seconds`), for the daily limit
  until midnight UTC. A page that is too complex is asked for in smaller parts.

## Security

- The API is GraphQL over POST. `queries.py` holds every request as fixed text; values travel as
  variables. A request that is not a single `query` cannot be built, and a test parses all of
  them. The app has no write scope.
- The token goes to `api.monday.com` only. Files are read without it, from the short-lived
  address monday.com names, and only from `monday.com` and `amazonaws.com` hosts over HTTPS.
  Redirects are not followed.
- Disconnecting gives the refresh token back to monday.com, which ends the whole authorization:
  no token of it works any more. Rudix then deletes its own copies. The app stays listed in
  monday.com until somebody uninstalls it there.

## What the tests cannot prove

The tests use a simulated service written from the documentation and the public schema. They do
not show how a real account formats activity log entries for bulk actions, how fast the log
follows a change, which hosts serve files in every region, or what a very large board costs.

## Sources

Read in December 2026.

- API reference guides: [rate limits](https://developer.monday.com/api-reference/docs/rate-limits),
  [errors](https://developer.monday.com/api-reference/docs/error-handling),
  [versions](https://developer.monday.com/api-reference/docs/api-versioning),
  [release notes](https://developer.monday.com/api-reference/docs/release-notes),
  [user changes in 2026-10](https://developer.monday.com/api-reference/docs/migrating-user-entity-to-2026-10)
- Data: [boards](https://developer.monday.com/api-reference/reference/boards),
  [items](https://developer.monday.com/api-reference/reference/items),
  [items_page](https://developer.monday.com/api-reference/reference/items-page),
  [next_items_page](https://developer.monday.com/api-reference/reference/next-items-page),
  [column values](https://developer.monday.com/api-reference/reference/column-values-v2),
  [updates](https://developer.monday.com/api-reference/reference/updates),
  [replies](https://developer.monday.com/api-reference/reference/replies),
  [docs](https://developer.monday.com/api-reference/reference/docs),
  [Markdown export](https://developer.monday.com/api-reference/reference/export-markdown-from-doc),
  [files](https://developer.monday.com/api-reference/reference/assets-1),
  [activity logs](https://developer.monday.com/api-reference/reference/activity-logs)
- People: [users](https://developer.monday.com/api-reference/reference/users),
  [teams](https://developer.monday.com/api-reference/reference/teams),
  [workspaces](https://developer.monday.com/api-reference/reference/workspaces),
  [account](https://developer.monday.com/api-reference/reference/account),
  [me](https://developer.monday.com/api-reference/reference/me)
- Sign-in: [OAuth 2.1](https://developer.monday.com/apps/docs/oauth-2-1),
  [Developer Center](https://developer.monday.com/apps/docs/the-developer-center)
- Hidden columns and items (seen as search summaries only, the pages refuse automated reading):
  [board permissions](https://support.monday.com/hc/en-us/articles/31152393208466),
  [column permissions](https://support.monday.com/hc/en-us/articles/360011926640)
