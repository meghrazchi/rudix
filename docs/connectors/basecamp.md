# Basecamp connector

Key: `basecamp`. Read-only, for the current Basecamp API (`3.basecampapi.com`).

## What is synced

Of the chosen projects of one account:

| Content | As | Notes |
|---|---|---|
| Message board messages with comments | conversation | published messages only |
| Docs & Files documents with comments | page | folders included |
| To-dos with comments | issue | open and completed, with list, state, due date, assignees |
| Docs & Files uploads | file | pdf, docx, txt, md by default; csv and json on request; up to 10 MB by default |

Not read: Pings, chats (Campfire), check-ins, card tables, schedules, email forwards, client
correspondence, cloud file and Google document links, files attached inside rich text, upload
comments, drafts. Archived and trashed items and projects leave at a following sync. A switched off
tool is not read and its items are removed.

## Setup at the provider

1. Register an app at <https://launchpad.37signals.com/integrations> with the redirect address
   that Rudix shows.
2. Put the client id and secret into the connector OAuth settings of Rudix.
3. An administrator connects, signs in, and picks projects.

Sign in with an account that is on every project to sync. A project the account only could join
is not offered and not read.

**Operator note:** Basecamp requires a `User-Agent` with a contact and may block apps it cannot
reach. Rudix sends its name and the web address of this installation (`FRONTEND_BASE_URL`), so keep
a way to contact you on that site.

## Scopes and tokens

The Launchpad sign-in has no scopes: the token can do whatever the signed-in person can, on every
account of that person. Rudix sends `GET` requests only. Access tokens last two weeks and are
renewed with the refresh token. Launchpad documents no address to give a token back, so after
disconnecting, remove the app in Basecamp as well.

The token goes only to `3.basecampapi.com` and, to list accounts, to
`launchpad.37signals.com/authorization.json`. A download is forwarded to a short-lived address,
which is called without the token and only on `basecamp.com`, `basecampapi.com`, or
`basecamp-static.com`.

## Settings

`projects` (shown), and under "Advanced": `include_messages`, `include_documents`,
`include_todos`, `include_files`, `include_comments`, `file_types`, `max_file_size_mb`. All
projects of one connection must be of one account.

## Who can read what

- Readers are the people on the project (`/projects/{id}/people.json`), of the type `User`.
  Agents, integrations, removed people, legacy clientside contacts, and unknown types get nothing.
- A client reads an item only when Basecamp marks it `visible_to_clients: true`, and the same for
  each of its comments. A missing mark closes the item to clients.
- People who could join an all-access project but have not, and account owners who are not on a
  project, are not readers.
- People carry no email address: Basecamp does not verify addresses and hides them from most
  users. Members link their account by signing in; Rudix reads `/my/profile.json` of the connected
  account once. This gives Rudix, for that one call, a token with all rights of the member (there
  is nothing smaller to ask for). Rudix never stores it and forgets it after the call, but Basecamp
  has no address to end it: it stays valid at Basecamp for up to two weeks, unless the member removes
  the app there.
- Membership changes arrive with the next sync. A changed client visibility arrives with the next
  sync too.

## How it syncs

Basecamp names no removed items, so every run reads all lists and unchanged items are not
ingested again. A run that reports changes is followed by a full pass, which removes what is gone:
deletions arrive by the second sync. Lists are paged by number, so each item missing from a full
pass is read by id before it is removed.

Reading a project, or an item in it, that the account could join makes it join (documented by
Basecamp). Rudix therefore reads inside a project only after the project list, which holds joined
projects only, named it in the same step. Items and comments are read under the address of that
project (`/buckets/{project}/...`, which Basecamp keeps "in perpetuity"), not by their number
alone, so an item that sits elsewhere by now does not lead into another project. What remains: a
person removed from an all-access project in that very moment could be joined again. Rudix sends no
request that changes anything else.

## Limits

- About 50 requests in 10 seconds per address, adjusted by Basecamp; `Retry-After` is followed.
  One page of a sync makes about 25 requests.
- Every run costs about one request per 100 items plus one per item with comments. Large accounts
  take long. Basecamp asks for HTTP caching, which the connector base cannot store.
- Of an item with very many comments the oldest 20 pages are read.
- A list, item, or list of project people that is refused or larger than 20 MB is passed over. Its
  stored items are then read one by one: what is not found (404) or closed to the account (403) is
  removed, and an unclear answer keeps the item. Their readers are the people of the project, which
  are read at every sync; a list of people that cannot be read empties after seven days.

## API terms

The terms (<https://37signals.com/policies/terms>, last updated November 24, 2026) bind use of the
API through third-party products, forbid use of the API in applications that record or watch
users remotely, and allow suspension for excessive requests. No sentence about indexing or AI use
of a customer's content was found. Have the current terms checked before offering the connector.

## Sources

- <https://github.com/basecamp/bc3-api> (README: User-Agent, pagination, rate limits, errors,
  downloads, person types)
- Its `sections/`: `authentication`, `projects`, `people`, `recordings`, `messages`, `documents`,
  `todos`, `uploads`, `comments`, `client_visibility`, `attachments`, `rich_text`

## Not verified

- That `/projects/recordings.json` returns the same fields as the single item (content,
  `visible_to_clients`, `comments_count`). A row without them is read by id.
- That `type=Todo` includes completed to-dos and to-dos outside any list.
- That to-dos and items in folders carry the effective client visibility they inherit.
- The host a download is forwarded to. Another host would leave files out.
- Whether a second sign-in ends an earlier token of the same person.
- What the project-scoped address answers for an item of another project (404 is expected; a
  forward would stop the run, not be followed).
- Whether Launchpad or Basecamp's own OAuth server is preferred for new apps; the latter has
  scopes, but the documentation read here describes registration at Launchpad only.

## What the tests cannot prove

The tests use handwritten and simulated answers. They do not show real payloads, real rate
limits, the real redirect host, or how quickly Basecamp reflects changes.
