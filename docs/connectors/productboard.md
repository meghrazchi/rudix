# Productboard

Read-only connector over the Productboard REST API v2. Version 1 of the API was retired on
8 July 2026 ([changelog](https://developer.productboard.com/changelog/2026-04-09)) and is not used.

## What is synced

One connection reads one workspace (the one chosen at sign-in). Each item is one document:

| Item | Contents |
|---|---|
| Products, components, features, subfeatures | Name, description, path of parents, status, health, progress, timeframe, team names, tags, custom fields |
| Objectives, key results, initiatives, releases, release groups | The same |
| Notes (only when switched on) | Name, tags, text; conversations are labelled "Customer" or "Agent" |

Only the item types the workspace has are read. Owners, creators, followers, customers, author
names, and custom fields that name people are left out. Text written inside a description or note
is indexed as it is, including names typed or mentioned there. Links between items (for example a
feature and its release) and attached files are not read.

| Setting | Default | Meaning |
|---|---|---|
| `include_notes` | off | Customer feedback notes. They often hold personal data |
| `include_planning` | on | Objectives, key results, initiatives, releases, release groups |
| `include_archived` | off | Archived items |

## Setup at Productboard

1. A member with admin access registers an OAuth 2.0 application at
   <https://app.productboard.com/oauth2/applications> with the redirect address of Rudix.
2. Give it the scopes `entities:read` and `notes:read`.
3. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` under `productboard`.
4. An administrator of the customer connects and approves. Productboard allows only makers with
   admin access to approve.

The API needs a Pro plan or higher.

## Scopes

| Scope | Why |
|---|---|
| `entities:read` | Items, their relationships, and the configuration of fields |
| `notes:read` | Notes. It is asked for at sign-in so that the setting works; no note is read while it is off |

Scopes for members, teams, and names or addresses of people are not asked for.

## Access

Every item is `unknown`, which is closed: nobody finds it in Rudix until an administrator decides
about the access of the connection.

Productboard can
[limit a product to certain teamspaces](https://support.productboard.com/hc/en-us/articles/1500012789762-Product-access-management)
(Enterprise), which hides it, its components, and its features from other members. The API has no
field and no call that tells this. It lists members and teams, but not what they may see, so no
reader list can be proven. Account linking is not offered. Items the signed-in person cannot see
are not synced. The person who signs in is an administrator, and administrators "always have maximum
access to all products", so **limited products are synced too**. Opening the connection to all
members opens them as well. The setup page says so. Whoever does not want that keeps the connection
closed.

## How syncing works

- The API offers no list of changes or deletions, so every run lists everything. Unchanged items
  give the same bytes and are not embedded again.
- An item missing from a full pass is read by id first. It is removed only when Productboard says
  it does not exist or is not open to this sign-in (404 or 403), it was merged, or the settings no
  longer include it. Deletions therefore arrive with a full pass, usually the second run.
- A type that Productboard refuses is passed over and logged, also notes when the role or the scopes
  do not allow them. Its stored items are then read by id, and those that are refused too are
  removed. Rudix has no place yet to tell the administrator, so check the sign-in when notes are on
  and none appear. The run fails when nothing can be read.
- A page position that is refused starts its type again, once. A position made with other settings is
  not used.
- The path is built from parent relationships. A parent that cannot be read is left out.

## Limits

- [50 requests a second](https://developer.productboard.com/reference/rate-limits) for each token.
  `Retry-After` is followed.
- [Cursor paging](https://developer.productboard.com/reference/pagination). The page size cannot
  be chosen. Only the `pageCursor` of a next link is used, never its address.
- An answer over 50 MB is refused; one text is cut at 1,000,000 characters.

## Terms

This is not legal advice. The
[Master Subscription Agreement](https://www.productboard.com/msa/) governs the use of the API and
refers to platform guidelines. In the parts checked, no rule forbids a customer from having a
third party index its own content, but the guidelines were not reviewed. Check the current texts
before offering the connector.

## Not verified

No real account was used.

- The sign-in guide describes the token and revoke calls with query parameters. Rudix sends the
  same fields in a form body, as OAuth 2.0 does.
- The guide uses `/oauth2/...`, the OpenAPI files of the reference name `/oauth/...`. The guide is
  followed.
- Whether an authorization request may name the scopes, and how an app that lacks `notes:read`
  answers it.
- Whether lists include the relationships of each item. When they do not, they are read per item.
- How the API treats products limited to teamspaces for the signed-in person.
- The name of the field with the numbers of a key result. It is found by its shape.
- Which fields deprecated or unusual custom field types use. Unknown shapes are left out.

## What the tests cannot prove

The simulated service (`tests/connector_simulation/providers/productboard.py`) follows the
documentation, not a live workspace. It cannot show the real page sizes, the real error answers,
the real shape of custom fields, or what a sign-in is allowed to see.

## Sources

- <https://developer.productboard.com/reference/listentities>
- <https://developer.productboard.com/reference/getentity>
- <https://developer.productboard.com/reference/listentityconfigurations>
- <https://developer.productboard.com/reference/listentityrelationships>
- <https://developer.productboard.com/reference/listnotes>
- <https://developer.productboard.com/reference/oauth-authorization-code>
- <https://developer.productboard.com/reference/response-field-control>
