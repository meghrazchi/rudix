# Aha! connector

Reads Aha! Roadmaps content of the workspaces an administrator chooses. Read-only: every request
is a GET to `https://<account>.aha.io/api/v1`.

## What is synced

One document per record:

| Record | Text | Setting |
|---|---|---|
| Feature | name, status, release, epic, initiative, tags, dates, description, requirements with their comments, comments | always |
| Epic, release, initiative, goal | name, a few fields, description (a release: its theme), comments | always |
| Document (workspace page) | name, content, comments | `include_documents`, on |
| Idea | name, status, description, internal comments | `include_ideas`, off |

Not synced: custom fields, attachments, scorecards, to-dos, strategy models, knowledge base
portals, portal idea comments, whiteboard drawings, and personal notes.

Only records that belong to a chosen workspace are read. Choosing a workspace line does not
choose the workspaces under it: tick each of them.

## Setup

1. Register an OAuth application at <https://secure.aha.io/oauth/applications> with the Rudix
   redirect address, and give Rudix its client id and secret (`CONNECTOR_OAUTH_CLIENTS`,
   `provider_key` `aha`).
2. In Rudix enter the account address (`acme` for `acme.aha.io`). Only one host label is
   accepted; `secure` and `www` are refused.
3. Sign in as an account administrator and choose the workspaces.

Sign in with an account that may list the users of the account and is a member of the chosen
workspaces.

## Scopes

Aha! documents no OAuth scopes. The token can do whatever the person who signed in can do,
including writing. Rudix only reads; a dedicated Aha! user with as few rights as the sync needs
limits what the token is able to do. Aha! also documents no refresh token, no expiry, and no
address to revoke a token: to end access, remove the authorization in Aha!.

## Who can see what

- Features, epics, releases, initiatives, goals, and ideas: the enabled users with a role in the
  workspace of the record (owner, contributor, developer, reviewer, viewer). Aha! is asked for the
  workspace users (`/products/{id}/users`) and for the account users (`/users`), which says who is
  enabled. When either list cannot be read, nobody gets access through it.
- Account administrators without a role in the workspace are not readers.
- Documents: **unknown**, so closed while source permissions apply. Aha! lets a document be
  restricted to some people or nobody, and the API does not say which documents are.
- A record that does not say its workspace: unknown.
- The API documentation does not say that user addresses are verified: an address opens documents
  only to the Rudix member it belongs to.

A change of workspace members reaches Rudix with the next refresh of the groups. A record moved to
another workspace changes its readers at the next sync.

## Sync, changes, and limits

- Aha! lists name records without their text, a comment does not change the time of its record,
  and Rudix uses no list of deletions. So **every run reads every record**: one request per record,
  plus its comments when it has any, and is a full pass: deleted and moved records are found in the
  same run. Unchanged text is not embedded again.
- A record that is not listed any more is read by id before it is removed. It goes when it is
  deleted (404), closed to the signed-in person (403), moved to a workspace that is not chosen, or
  no longer part of the settings. Any other refused answer keeps it. A refused or oversized list is
  passed over; the run fails only when every list is refused.
- Aha! allows 300 requests a minute and 20 a second for the whole account, shared with other
  integrations. A wait of up to 5 seconds is waited out; a longer one (`X-Ratelimit-Reset`) puts
  the run off; what was read before counts. 3,000 records need at least 3,000 requests, so about 10
  minutes, and 50,000 records about three hours. The place in the walk is kept after every 20
  requests or so, and a run goes on in as many tasks as it needs. Choose a sync interval that is
  longer than a run, because the limit is shared with the customer's other integrations.
- At most 50 workspaces per connection. Per record at most 150 comments are read, and comments of at
  most 10 requirements; a note in the text says when some are missing.

## Terms

Before offering the connector, check the [Aha! terms of service](https://www.aha.io/legal/terms_of_service)
with your legal contact. They restrict making the service available to third parties; we found no
clause about indexing or AI use of a customer's own content through the API.

## API pages used

- <https://www.aha.io/api> (host, rate limits, paging, User-Agent)
- <https://www.aha.io/api/oauth2>
- <https://secure.aha.io/openapi.json> (paths, fields, roles)
- <https://support.aha.io/aha-roadmaps/account/billing-and-users/user-permissions>
- <https://support.aha.io/aha-knowledge/support-articles/documents/manage-documents/control-workspace-document-access~7400458815692159438>

## Not verified

No real account was used. These are not stated in the pages above:

- whether `/products/{id}/{kind}` lists only the records of that workspace or also of those below
  (Rudix drops the others either way), and whether `/products/{id}/pages` includes sub-documents;
- the full response of each record, in particular that goals and ideas carry `product_id`
  (without it a record stays closed);
- whether `/products/{id}/users` includes people who inherit access from a workspace line (when it
  does not, they stay without access; Rudix never adds people of another workspace), and who may
  call `/users`;
- that the token exchange takes a form body, and that tokens do not expire;
- the answer for a record the signed-in person may not see (403 or 404);
- that the numeric roles 20, 30, 35, 40, and 50 are the only ones with access.

Aha! asks for a contact in the User-Agent. Rudix sends its name and the web address of this
installation (`FRONTEND_BASE_URL`).
