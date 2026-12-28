# Notion Connector

Read-only sync of Notion pages. Provider key: `notion`.

## What is synced

The chosen pages and databases with everything below them:

- Pages (`cloud_file`), also those in databases. Their blocks are ingested as text, down to
  `max_page_depth`. A page also contains the text of the child pages below it.
- Databases (`folder`), without content of their own.

**Not synced:**

- **Comments are not ingested.** With `include_comments` they are stored as items and listed, but no
  document is made of them: they cannot be searched and are never used in an answer.
- **Attachments are not fetched.** Files, images, and PDFs on a page are not read;
  `include_attachments` has no effect.

## Setup at Notion

1. In the [developer portal](https://app.notion.com/developers/connections), create a public
   connection with the capability to read content and the callback address
   `https://<your-domain>/api/v1/connectors/oauth/callback`. Reading comments is a capability of
   its own.
2. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `notion`.
3. People choose at sign-in which pages Rudix may read.

## Settings

After signing in, an admin picks pages and databases from a list with a search by name. The list shows
what is at the top of the workspace, or shared without the page above it; a search finds pages and
databases at every level.

| Setting | Default | Meaning |
|---|---|---|
| `page_ids` | must be chosen | The chosen pages and databases with everything below them (`page:<id>`, `database:<id>`). A plain id typed in earlier stays valid and means only that page |
| `database_ids` | none | Only for older connections: these databases with the pages directly in them |
| `max_page_depth` | 5 | Levels of nested blocks, 1 to 10 |
| `include_comments`, `include_attachments` | off | See above |

## Sync and deletions

- Notion has no change log and cannot list what is below a page. Each sync therefore goes through the
  list of everything that is shared with Rudix and follows each entry upwards; unchanged pages are not
  read. Share only what is needed: the more is shared, the longer a sync takes.
- New, changed, and renamed pages arrive with the next sync. Pages in the trash, and pages moved out of
  the chosen ones, are removed with the next sync.
- When Notion does not say what is above a page, the page is not added, and one that is there already
  stays.
- Notion documents that its [search](https://developers.notion.com/reference/search-optimizations-and-limitations)
  is no complete list. A full pass therefore reads each missing page by id, and removes it only when
  it is gone, in the trash, outside of the chosen ones, or no longer shared. One run stops after
  `CONNECTOR_SYNC_MISSING_CHECKS_PER_RUN` (200) pages that still exist; the others follow in later
  full passes.
- A changed choice needs a full pass, which is the sync after the one that notices it.

## Access

**Notion does not say who may open a page.** Its API has no call for it, and its webhook about changed
sharing names no people. Rudix does not guess: every page is reported as unknown.

| Policy of the connection | Who sees the synced pages |
|---|---|
| `enforced` (new connections) | Owners, admins, and the person who connected the account; nobody else |
| `record_only` (older connections, or after an admin decides so) | Everybody whose role and collections allow it, whatever the sharing in Notion |

To open a new connection, an admin sets the policy `record_only` with
`PUT /connectors/{id}/source-access`. That opens **every** synced page to them, also pages that only a few
people can open in Notion. Choose only pages that all these people may read, and use one connection for
each audience. Collections and access rules narrow it further
([Authorization system](../22_AUTHORIZATION_SYSTEM.md)).

## Upgrade of older connections

- Older connections keep their settings, documents, and policy (`record_only`), and go on without a new
  sign-in and without an additional full pass. Nobody gains or loses access by the update.
- Ids typed in earlier keep their exact meaning. To read also what is below such a page, choose it from the
  list. The list replaces `page_ids`; clear `database_ids` if they are chosen from the list too.
- A connection without a choice goes on syncing everything that is shared with Rudix. As soon as something
  is chosen, only that is synced and the rest is removed.
- An older connection whose policy an admin had already set to `enforced` was closed for members, and stays
  so.
- No new permission is needed at Notion.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). They cannot show how long the
way upwards takes in a large workspace (Notion allows about three requests per second), and how soon the
search shows a page that was moved.

## Provider pages

- [Search](https://developers.notion.com/reference/post-search),
  [parents of an entry](https://developers.notion.com/reference/parent-object)
- [Request limits](https://developers.notion.com/reference/request-limits)
- [Changelog](https://developers.notion.com/page/changelog)
