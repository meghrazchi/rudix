# Notion Connector

Read-only sync of Notion pages. Provider key: `notion`.

## What is synced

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

| Setting | Meaning |
|---|---|
| `page_ids`, `database_ids` | Only these; empty means everything that is shared with Rudix |
| `max_page_depth` | Levels of nested blocks, 1 to 10, default 5 |
| `include_comments`, `include_attachments` | See above |

## Sync and deletions

- Notion has no change log, so each sync goes through the list again; unchanged pages are not read.
- Pages in the trash are removed with the next sync.
- Notion documents that its [search](https://developers.notion.com/reference/search-optimizations-and-limitations)
  is no complete list. A full pass therefore reads each missing page by id, and removes it only when
  it is gone, in the trash, or no longer shared. One run stops after
  `CONNECTOR_SYNC_MISSING_CHECKS_PER_RUN` (200) pages that still exist; the others follow in later
  full passes.

## Access

The connector does not report who may open a page in Notion. Everybody in the organization whose role
may view documents can find the synced pages. Decide with collections and access rules who may use
them ([Authorization system](../22_AUTHORIZATION_SYSTEM.md)), and share with Rudix only pages that all
these people may read.

## Not proven

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md).
