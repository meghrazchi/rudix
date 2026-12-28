# Airtable Connector

Read-only sync of chosen Airtable bases. Provider key: `airtable`.

## What is synced

- Records (`record`) of all tables of the chosen bases: base, table, every filled field by name,
  and comments. Values are written the way Airtable shows them, so linked records appear with
  their name, and prices and dates in the format of the field (times in UTC).
- Files (`attachment`) in attachment fields: PDF, DOCX, TXT by default; MD, CSV, and JSON when
  selected. Larger and empty files are skipped.

**One record is one document.** An answer then cites and opens exactly the record it comes from,
and an edit embeds one small document again. Rows grouped into blocks would share one hash and one
link, and one new row could shift every block after it. The price: a question about a whole table
("how many", "list all") only sees the records that the search finds.

Not synced:

- empty rows, files attached to comments, interfaces, views, automations, and descriptions;
- fields that change although nobody edits the record: formulas with `NOW()` or `TODAY()`, fields
  computed from them, and "last modified" fields. Every sync would embed such records again;
- buttons, invalid formulas, and the short-lived addresses of files inside formulas;
- of a record with very many comments, all but the newest 1,000.

## Setup at Airtable

1. Open [airtable.com/create/oauth](https://airtable.com/create/oauth) and register an OAuth
   integration with the redirect URL `https://<your-domain>/api/v1/connectors/oauth/callback`.
2. Generate a client secret, and enable the scopes below.
3. Add a support email, a privacy policy URL, and a terms of service URL. Without them only the
   owner of the integration can sign in.
4. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `airtable`.
5. When signing in, the administrator picks at Airtable which bases or workspaces Rudix may see.
   A base added later has to be added there too. An Enterprise admin may have to allow the
   integration first.

## Scopes

| Scope | Why |
|---|---|
| `data.records:read` | Records and files |
| `data.recordComments:read` | Comments |
| `schema.bases:read` | List of bases, names of tables and fields |
| `workspacesAndBases:read` | Collaborators of a base, which decide who finds its records |
| `enterprise.groups:read` (optional) | Members of user groups. Airtable grants it only to members of an Enterprise account, so it is not asked for by default |

All of them only read. The sign-in uses a proof key (PKCE). Access tokens live for 60 minutes. Each
refresh token works once and ends after 60 days without use; then somebody has to sign in again.

## Settings

After signing in, an administrator picks bases from a list and is done.

| Setting | Meaning |
|---|---|
| `base_ids` | The chosen bases, at most 50, with all their tables |
| `include_comments`, `include_files` | Default on |
| `file_types` | Default `pdf`, `docx`, `txt`; also `md`, `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25 |

## Access

Inside a base Airtable has no narrower reading rights for collaborators: hidden fields, filtered
views, and editing permissions do not stop anybody from reading. So all records of a base have the
same readers. They are stored as one group per base, read again at the end of every run.

| At Airtable | In Rudix |
|---|---|
| Collaborator of the base or its workspace (read-only, commenter, editor, creator, owner) | Reader |
| Member of a user group that is a collaborator | Reader only with `enterprise.groups:read`; otherwise not, unless added personally too |
| Interface-only collaborator, portal guest, access through a permission set only | No reader: the API does not say which part they see |
| Open invitation, share link | No reader |
| Collaborator lists missing in the answer | Unknown: nobody |

- A base is never public in Rudix, whatever share links it has.
- Airtable's API names the address of every collaborator but does not say whether the person has
  confirmed it. Rudix uses it as it is. A wrong address can only give access to the Rudix user who
  owns that address, to a base somebody shared with that address. Because every collaborator has an
  address, linking an own account is not offered.
- When a base can no longer be read, its members in Rudix are emptied after
  `CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS`.

## Sync and deletions

- Airtable has no list of changes that a read-only app can poll. Webhooks need `webhook:manage`,
  which also creates and deletes them. A filter by "last modified" shows neither deleted records
  nor changed comments, lookups, or names of linked records. So every run lists the bases, with
  100 records a call.
- New, edited, and renamed records arrive with the next run. A listing does not show what is gone:
  a run that is not a full pass asks for one, so a deleted record or file disappears at the latest
  with the second run. The engine holds back a full pass that misses too much.
- Comments are read only when a record changed or its number of comments did. An edited comment,
  or one deleted while another is added, arrives with the next change of the record.
- A chosen base that is deleted or no longer shared with the connection is left out, and its
  records are removed. When none can be read, the run stops with a message and removes nothing.
- Airtable may forget the position in a table after a break. The table then starts again;
  unchanged records are not embedded a second time.
- Renaming a base, table, or field writes its records again.
- Airtable does not say when a record was changed. Rudix shows the time it was created.
- The cursor holds ids and Airtable's position in one table. No names, no people, no text.

## Limits

- Five calls a second per base; Rudix keeps its calls apart. After a refusal it waits 30 seconds.
- Airtable also counts calls per month and workspace: 1,000 on Free, 100,000 on Team. A run costs
  about one call per 100 records, once more for tables with attachment fields, and three per base.
  A base with 10,000 records costs about 100 to 200 calls a run: choose a daily interval on Team.
  Free is only enough for a trial. When the calls are used up, the run waits and tries again
  every hour, and fails after several attempts.
- The first sync also costs two calls per record with comments and two per file.

## Security

- The only request that is not a GET is `listRecords`, the documented form of the listing with its
  parameters in the body. It reads.
- The token goes to `api.airtable.com` only. Files are read without it, over HTTPS and only from
  `airtableusercontent.com`. Their addresses expire after two hours, so each is asked for right
  before it is used and never stored. Redirects are not followed.
- Airtable documents no address to give a token back. Disconnecting deletes the tokens in Rudix.
  To end the authorization at Airtable, remove the integration in the account settings there.

## Terms

Airtable's [developer terms](https://airtable.com/company/developer-terms) allow storing data "solely
as necessary to provide an Integration's functionality to its Users", ask for encryption and a public
privacy policy, and forbid selling data, building user profiles, and competing with Airtable. We
found no clause about search indexes or AI. An operator should read them before offering the
connector to customers.

## What the tests cannot prove

The tests use a simulated service written from the documentation. They do not show:

- how a real base writes unusual fields as text; Airtable says this format may change, and a change
  would embed all records once more;
- whether permission sets (beta) can hide a part of a base from people who are listed as normal
  collaborators. The API documentation names them only as an access level;
- whether every plan returns the full collaborator lists, as the documentation says;
- which host serves files in every region, and how long a position in a table stays valid.

## Sources

Read in December 2026.

- Data: [list bases](https://airtable.com/developers/web/api/list-bases),
  [base schema](https://airtable.com/developers/web/api/get-base-schema),
  [list records](https://airtable.com/developers/web/api/list-records),
  [get record](https://airtable.com/developers/web/api/get-record),
  [comments](https://airtable.com/developers/web/api/list-comments),
  [field types](https://airtable.com/developers/web/api/field-model),
  [time zones](https://airtable.com/developers/web/api/model/timezone)
- People: [base collaborators](https://airtable.com/developers/web/api/get-base-collaborators),
  [user groups](https://airtable.com/developers/web/api/get-user-group),
  [editing permissions](https://support.airtable.com/docs/using-field-and-table-editing-permissions)
- Sign-in: [OAuth reference](https://airtable.com/developers/web/api/oauth-reference),
  [OAuth guide](https://airtable.com/developers/web/guides/oauth-integrations),
  [scopes](https://airtable.com/developers/web/api/scopes)
- Limits: [rate limits](https://airtable.com/developers/web/api/rate-limits),
  [errors](https://airtable.com/developers/web/api/errors),
  [monthly calls](https://support.airtable.com/docs/managing-api-call-limits-in-airtable),
  [file addresses](https://support.airtable.com/docs/airtable-attachment-url-behavior)
