# Pipedrive

Read-only connector (key `pipedrive`) for one Pipedrive company per connection.

## What is synced

| Item | Content | API |
|---|---|---|
| Deals (also archived) | Title, value, status, pipeline, stage, lost reason, expected close date, owner, organization, contact, notes | v2 `deals`, `deals/archived` |
| Organizations | Name, address, website, owner, notes | v2 `organizations` |
| Leads (also archived, not converted ones) | Title, value, expected close date, owner, organization, contact, notes | v1 `leads`, `leads/archived` |
| Files | PDF, DOCX, TXT, and CSV up to 25 MB attached to the records above | v1 `files` |

Not synced: mail (and files that came with mail), activities and their files, people as items,
products, projects, custom fields, labels, note comments, inline images, Google Drive links.
A contact or organization name is written into a deal or lead only when everyone who may read the
deal may also see that contact or organization. At most 500 notes of a record are read.

Pipedrive retired a list of v1 endpoints (deals, organizations, persons, pipelines, stages,
activities, products, item search) in favor of v2. Leads, notes, files, users, and
`permittedUsers` are not on that list and have no v2 list endpoint, so the connector uses v1 for
them.

## Setup

1. In the [Developer Hub](https://app.pipedrive.com/developer-hub) (a developer sandbox account is
   needed to open it) create an app and set the callback address of your Rudix installation.
2. Under "OAuth & access scopes" tick exactly: `base`, `deals:read`, `contacts:read`,
   `leads:read`, `users:read`. A sign-in that returns more (for example a write scope) or less is
   refused.
3. Give Rudix the client id and secret.
4. In Rudix, sign in **as a Pipedrive administrator with company-wide (global and deals) admin
   rights**. Records the connected person cannot see are not read.

Settings: what to sync (deals, organizations, leads), notes on or off, files on or off.

## Access

Pipedrive has visibility levels (owner, owner's visibility group, with sub-groups, entire
company), but the same number means different things on different plans, and the API does not
list the members of a visibility group. The connector therefore asks `permittedUsers` for every
deal, organization, lead, and linked contact, and trusts only that list.

- **All Pipedrive users**: when every active user of the company is on the list, and the connected
  person is a global administrator (else the user list might be partial). The item names one group;
  its members are the active users, read after every sync. Nothing is ever `public`: members of the
  Rudix organization without an active Pipedrive user see nothing.
- A user who joins later is not in that group until the full pass that follows has asked Pipedrive
  again. A deactivated user who is activated again is in it at once.
- **Otherwise**: the users on the list, one by one.
- **Unknown (closed)**: the list cannot be read (403, 404, or an unexpected answer).
- A file is readable only by people who may see every record it hangs on (deal or lead,
  organization, contact). A file that also hangs on a product or project stays closed (unknown),
  because their readers are not asked for. A file goes when its deal or lead is deleted or converted.
- Note text follows the record that holds it. A note goes to a deal or lead when it is linked to
  one, and to an organization only when it is linked to nothing else.

A user's email is given only for users who accepted their invitation. Pipedrive's
[help page](https://support.pipedrive.com/en/article/change-login-email-address) says a new login
address is confirmed with a code sent to it, but for single sign-on accounts the confirmation goes
to the old address. An address opens documents only to the Rudix member it belongs to.

Account linking is not offered: people are matched by their email address. A Rudix member who uses
another address in Pipedrive sees nothing.

## When changes arrive

| Change | Arrives |
|---|---|
| New or edited deal, organization, lead, note, or new file | next sync |
| Deleted deal, and its files as far as Pipedrive still lists them | next sync |
| Visibility of one record changed (and the files of that deal or organization) | next sync, as far as Pipedrive moves `update_time` |
| Users added, deactivated, or their role or rights changed | the sync after the next one (full pass) |
| Deleted organization, lead, note, or file; a converted lead; a person moved to another visibility group; a contact's visibility; files of a lead | next full pass (`CONNECTOR_SYNC_FULL_PASS_DAYS`) |

More than 20 removals in one delta run are not believed; a full pass checks them. After a full
pass every missing item is read by id before it is removed. A record that Pipedrive refuses to
answer about (400) is passed over and stays as it was.

## Limits

Pipedrive gives each company a daily [token budget](https://pipedrive.readme.io/docs/core-api-concepts-rate-limiting)
(30,000 times a plan factor times seats) shared by all its integrations, and a burst limit per
2 seconds. A first pass costs roughly 30 to 60 tokens per deal (permissions, notes, contact), so a
large company on a small plan needs more than a day. Short limits are waited out; a used-up budget
is retried after an hour.

## Terms

The [Developer Agreement](https://www.pipedrive.com/en/developer-agreement) asks for the
customer's express consent for how data is used and processed. No clause about indexing or AI use
was found; have it checked before offering the connector.

## Not verified

No real account was used. To check with one:

- that `permittedUsers` includes administrators and followers and respects pipeline visibility
  (if it ignored pipeline restrictions, deals could be open to more users than in Pipedrive);
- that a visibility change moves `update_time`;
- the separator of `scope` in the token answer;
- whether a file download answers with the bytes or redirects (both are handled, the token never
  leaves the company host);
- the paging fields of the v1 lead lists, and the `remote_location` values of ordinary files;
- that `GET /v2/deals/{id}` returns archived deals.

## Sources

- [OpenAPI v1](https://developers.pipedrive.com/docs/api/v1/openapi.yaml) and
  [v2](https://developers.pipedrive.com/docs/api/v1/openapi-v2.yaml)
- [Deprecation of selected v1 endpoints](https://developers.pipedrive.com/changelog/post/deprecation-of-selected-api-v1-endpoints)
- [OAuth](https://pipedrive.readme.io/docs/marketplace-oauth-authorization),
  [revoking tokens](https://pipedrive.readme.io/docs/app-uninstallation),
  [scopes](https://pipedrive.readme.io/docs/marketplace-scopes-and-permissions-explanations),
  [registering an app](https://pipedrive.readme.io/docs/marketplace-registering-the-app)
- [Visibility groups](https://support.pipedrive.com/en/article/visibility-groups)
