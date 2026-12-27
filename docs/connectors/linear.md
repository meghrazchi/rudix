# Linear connector

Provider key `linear`. Read only: Linear has one GraphQL address, `https://api.linear.app/graphql`,
and GraphQL uses `POST` for reading too. The client can send only the fixed queries in
`providers/linear/queries.py`, with values as variables. A test parses each of them and refuses
anything that is not a single `query`.

## What is synced

Only what belongs to the teams an administrator chose.

| Linear | Rudix item | Text |
|---|---|---|
| Issue | `issue` `issue:<id>` | Number, title, status, priority, assignee, project, labels, description, comments |
| Project | `record` `project:<id>` | Name, status, lead, dates, summary, overview, project updates with their health |
| Document of a team, of its projects, or of its issues | `wiki_page` `document:<id>` | Title and content |

Of a very long discussion the newest 775 comments (or project updates) are read.

Not synced: attachments and uploaded files, initiatives, cycles, releases, customer requests,
comments on documents, projects, and project updates, personal documents, workspace documents
(they belong to no team), and documents of initiatives, cycles, and releases.

## Setup at Linear

1. An admin of the Linear workspace opens
   [Settings, API, Applications, new](https://linear.app/settings/api/applications/new) and
   creates an app with the Rudix redirect URL as callback. Make the app public only when other
   Linear workspaces connect to the same Rudix deployment.
2. Put its client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `linear`.
3. In Rudix: connect, sign in, and choose the teams.

The connection reads what the signed-in person can open. A private team is offered only when that
person is a member of it.

**Scope.** `read`, nothing else. It covers all the queries and grants no write access
([OAuth](https://linear.app/developers/oauth-2-0-authentication)). Sign-in uses a proof key
(PKCE). Access tokens live 24 hours, refresh tokens 30 days from the last refresh: a connection
that does not sync for 30 days has to sign in again.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `team_ids` | chosen from the list | The teams to read, up to 200 |
| `include_projects` | on | Projects with their updates |
| `include_documents` | on | Documents |
| `include_archived` | on | Archived items too. Linear archives closed issues by itself |

Changing a setting starts a full pass.

## Changes and deletions

- The full pass lists by creation time, which never changes, so an item edited meanwhile is not
  missed.
- A delta asks for everything touched since the last run, with 10 minutes of overlap: the item
  itself, a comment of an issue, an update of a project, and the project or issue of a document
  ([filtering](https://linear.app/developers/filtering)). This question carries no text, because
  it also covers other teams: that is how an item moved to a team nobody chose is found and
  removed. Only the chosen ones are then read.
- Trashed items are removed. Linear keeps them in
  [the trash for 30 days](https://linear.app/docs/delete-archive-issues); after a longer pause
  the next run is a full pass.
- A chosen team that disappears or comes back asks for a full pass.

Found only by the full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days): a deleted comment or
project update when Linear does not mark its parent as updated, a comment on a passage of an
issue's description (the filter does not cover those), and an item moved to a private team that the
signed-in person cannot open.

## Access

Items are `restricted` to the group `team:<id>` of each team they belong to
([private teams](https://linear.app/docs/private-teams),
[roles](https://linear.app/docs/members-roles)). The people of a team are read at the end of every
run, together with its visibility, so a team that becomes private closes with the next sync.

| Team | Who reads it |
|---|---|
| Public | Every active member of the workspace who is not a guest, and the guests in the team |
| Private | Its members |
| Restricted (inside a private team), or a visibility we do not know | Its members |
| Deleted, or hidden from the connection | Nobody |

- An issue follows its team. A project is open to the people of each of its teams, as in Linear.
  Teams that the connection cannot see are left out, so their people may miss a project.
- A document follows its team, its project, or its issue.
- `unknown` (closed): an item without a readable team, and a document without general access, which
  is a personal one.
- Disabled accounts and app users are never readers. Linear confirms an
  [address](https://linear.app/docs/profile) before it is used, so it is given as the email.
- When a text is read again after the listing, so are the teams of the item. If it moved to another
  team in between, nobody gets the new text until the next sync.
- Never wider, sometimes narrower: people with whom a single issue or document was shared, members
  of a private parent team, and admins who did not join a private team do not get access.
- The text leaves out the names of a project's teams and the parent issue: not every reader can
  see those.

## Limits

[Per signed-in person and app](https://linear.app/developers/rate-limiting): 5,000 requests and
2,000,000 complexity points an hour (more on larger plans), and at most 10,000 points for one query.
Queries read 25 items with their first 25 comments; a test adds up the points of every query with
its largest page. An issue costs about 145 points, so a first sync reads roughly 13,000 issues an
hour. On `429` or the error code `RATELIMITED` the sync waits as long as `Retry-After` says, or until
the used-up quota is full again.

Answers with errors are never used, not even when they hold partial data.

## What the tests cannot prove

The simulated workspace follows Linear's documentation and its
[published schema](https://github.com/linear/linear/blob/master/packages/sdk/src/schema.graphql).
Only a real workspace shows:

- whether trashing or archiving a project or document moves its `updatedAt`. If not, the full pass
  finds it (for issues the time of archiving is asked too);
- whether `includeArchived` returns trashed items for all three kinds, as the schema says for
  issues;
- the exact error codes besides `RATELIMITED`, which the documentation does not list;
- whether comments of archived issues are still returned without asking for archived ones.
