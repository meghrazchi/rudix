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
   (3LO) app, add the Confluence API with the scopes below, and set the callback address
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
2. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `confluence`, or for `atlassian`
   to share one app with Jira.

When an account can open several sites, the first one is used.

## Scopes

| Scope | Why |
|---|---|
| `read:confluence-content.all` | Read pages (required) |
| `search:confluence` | Find pages and changes |
| `read:confluence-space.summary`, `read:confluence-content.summary`, `read:confluence-user`, `readonly:content.attachment:confluence` | Asked for as well: spaces, summaries, people, attachments |
| `offline_access` | Refresh token |

Give the app all of them: the sign-in asks for the whole list.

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

The connector does not report who may open a page in Confluence. Everybody in the organization whose
role may view documents can find the synced pages. Decide with collections and access rules who may
use them ([Authorization system](../22_AUTHORIZATION_SYSTEM.md)), and sync only spaces that all these
people may read.

## Not proven

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). Atlassian publishes the
address that takes a token back, but not the body it expects; Rudix sends the standard form.
