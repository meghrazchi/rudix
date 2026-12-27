# GitBook connector

Key `gitbook`, package `backend/app/domains/connectors/providers/gitbook/`. Read only.

## What is synced

- The document pages of the chosen spaces, and of every space in the chosen collections
  (nested collections included), as Markdown with their path: space, then the pages above.
- The live revision only. Open change requests and drafts are not read.
- Groups only name the path. Link pages, pages still in the `computed` form, uploaded files, and
  comments are left out. Rudix never follows a file address.

## Setup

1. In GitBook, as an organization administrator, create a token with read-only access under
   [developer settings](https://app.gitbook.com/account/developer).
2. In Rudix, enter the token. When it reaches more than one organization, also enter the
   **Organization ID** (advanced). One connection reads one organization.
3. Choose spaces and collections.

A token has no scopes: it is read-only or read and write, and never does more than its account.
Use a read-only token of an account that can open everything that is to be synced. Rudix sends
only `GET` requests to `api.gitbook.com`.

GitBook's reference also lists an OAuth authorization code flow. No page says how a third party
registers an app for it, so the connector uses a token.

| Setting | Meaning |
|---|---|
| `sources` | Spaces (`space:<id>`) and collections (`collection:<id>`) to sync |
| `organization_id` | Advanced. Needed only for a token with several organizations |

## Access

- The readers of a space are the people GitBook lists with a role on it
  (`permissions/aggregate`, which already includes teams, collections, and the organization's
  default), as far as they are active members or guests of the organization. A disabled
  membership, or one whose state is not said, gives nothing.
- A space is open to everyone only when a **published site with visibility `public`** shows it,
  through a site space that is no draft, not hidden, and has no condition, and the site has no
  adaptive content. Every section group and section above it (read from the site's navigation
  structure) has to be live and without a condition; a section also not hidden. Otherwise, or
  when the structure cannot be read, the space is not public through that path. Unlisted,
  share-link, and visitor-authenticated sites open nothing.
- A page with a visitor condition, on itself or above it, is never public.
- When the readers of a space cannot be read, they are `unknown`. When the sites cannot be read,
  nothing is public.
- Addresses come from GitBook. Its documentation does not say that they are verified; an address
  opens documents only to the Rudix member it belongs to.
- A change of readers or of a site reaches Rudix with the next sync.

## Changes and deletions

Every run reads the spaces with their revision, the members, the sites, and the readers of each
chosen space. The pages of a space are listed only when its revision, name, or readers changed,
so an unchanged space costs one request. A page is downloaded again when its `updatedAt`, title,
or path changed (a page without `updatedAt`: with every new revision of its space).

A page that is no longer in its space is removed. Twenty or more and at least half missing at
once are checked by a full pass first. A space that left the selection is removed the same way.

A chosen space (or one in a chosen collection) that answers 403 or 404 for its pages, or that
left the list and answers 403, 404, or as deleted or moved to another organization, is lost: its
pages are removed from Rudix in that sync, however many there are, and come back when access
does. A space that left the list but can still be read is synced as before. The page list is asked for only after a change of
the space or its readers; while both read as before, the stored pages stay with those readers. A 429, a server
error, or a timeout removes and closes nothing. An answer that is too large or malformed keeps
the space's pages. A list without a single space removes nothing and fails the run.

## Limits

- GitBook allows about 5,000 requests per hour and token. A download takes two requests (the
  page and the readers of its space). On a 429 the run waits as long as GitBook says.
- Up to 200 chosen sources and 50,000 pages per connection.
- The page list of a space comes in one answer of at most 20 MiB.

## Terms

GitBook's [terms](https://gitbook.com/docs/policies/terms) do not speak about third-party
indexing or AI use of customer content. Section 4.4 forbids automated extraction from the
service, with exceptions such as archiving one's own customer data, and section 4.5 offers the
API for import and export of content. A customer should confirm that their agreement covers this
use before connecting.

## Not verified

The connector was written from the public documentation and tested against a simulation, never
against GitBook itself. Not stated on an official page, or not checked:

- That `updatedAt` of a page changes with every edit. A change of a reusable block that several
  pages show may not change it, so those pages keep their old text until they are edited.
- That a published site shows the live revision of its spaces at once.
- That the navigation structure names every condition that limits who sees a space.
- That the spaces list holds exactly the spaces the token can open, and that
  `permissions/aggregate` can be read by every account that can open a space.
- The status GitBook answers for a space or page the token may not see (403 or 404).
- The form of a token. The reference documents no error answers for most operations.

## Where stored readers can outlive the source

The shared sync base has no way to close a stored item without listing it again.

- A full pass (not a delta) that misses at least the delete guard's share of all items holds the
  deletions back until a second full pass confirms them, also for lost spaces.
- A space whose page list is too large or malformed keeps its pages with their old readers.
- When the organization lists no space at all (for example the only space was deleted), the run
  fails and nothing is removed.

Removing the connection, or the space from the selection, ends these.

## Sources

- [Authentication](https://gitbook.com/docs/developers/gitbook-api/authentication),
  [pagination](https://gitbook.com/docs/developers/gitbook-api/pagination),
  [rate limits](https://gitbook.com/docs/developers/gitbook-api/rate-limiting),
  [errors](https://gitbook.com/docs/developers/gitbook-api/errors)
- [Organizations](https://gitbook.com/docs/developers/gitbook-api/api-reference/organizations/get-the-list-of-organizations-for-the-currently-authenticated-user),
  [members](https://gitbook.com/docs/developers/gitbook-api/api-reference/organizations/organization-members/list-all-organization-members)
- [Spaces](https://gitbook.com/docs/developers/gitbook-api/api-reference/spaces/list-all-spaces-in-an-organization),
  [collections](https://gitbook.com/docs/developers/gitbook-api/api-reference/collections/list-all-collections),
  [space permissions](https://gitbook.com/docs/developers/gitbook-api/api-reference/spaces/space-permissions/list-all-space-users-permissions)
- [Page list](https://gitbook.com/docs/developers/gitbook-api/api-reference/spaces/space-content/list-all-pages-in-a-space-with-their-hierarchy-and-metadata),
  [page](https://gitbook.com/docs/developers/gitbook-api/api-reference/spaces/space-content/get-a-single-page-from-a-space-by-its-id)
- [Sites](https://gitbook.com/docs/developers/gitbook-api/api-reference/docs-sites/list-all-documentation-sites-in-an-organization),
  [navigation structure](https://gitbook.com/docs/developers/gitbook-api/api-reference/docs-sites/site-structure/get-the-full-navigation-structure-of-a-site)
