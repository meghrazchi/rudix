# Confluence Connector

Read-only sync of Confluence Cloud pages. Provider key: `confluence`.

## What is synced

- Pages (`wiki_page`) of the chosen spaces, or of every space the connected person can open. The
  text of the page is ingested as a document.

**Not synced:**

- **Comments are not ingested.** With `include_comments` they are stored as items and listed, but no
  document is made of them: they cannot be searched and are never used in an answer.
- **Attachments are not fetched**, whatever their format. Text inside attached files is not found.
- Blog posts, whiteboards, and databases.

## Setup at Atlassian

1. In the [developer console](https://developer.atlassian.com/console/myapps/), create an OAuth 2.0
   (3LO) app, add the Confluence API with the scopes in
   [the registration](../16_CONNECTOR_PLATFORM.md), and set the callback address
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
2. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `confluence`, or for `atlassian`
   to share one app with Jira.

When an account can open several sites, the first one is used.

## Settings

| Setting | Meaning |
|---|---|
| `space_keys` | Spaces to read; empty means all |
| `cql_filter` | An additional condition in Confluence's query language |
| `include_comments` | Lists comments, see above |

## Sync and deletions

- Changed and new pages arrive with the next sync.
- Moves and deletions arrive only with a full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days, or
  with a full sync by hand).

## Access

The connector does not report who may open a page in Confluence. Decide with collections and roles
who may use the connection.

## Not proven

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). Atlassian publishes the
address that takes a token back, but not the body it expects; Rudix sends the standard form.
