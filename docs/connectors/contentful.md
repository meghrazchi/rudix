# Contentful connector (`contentful`)

Read-only. One connection reads the published content of one environment of one space.

## What is synced

- **Entries** of the content types the admin chooses: one document per entry with its title (the
  display field), content type, and fields. Rich text becomes readable text (headings, lists,
  quotes, tables, links); Markdown stays Markdown, with images reduced to their alternative text.
- **Linked entries** of the **chosen** content types are written into the entry that links them,
  one level deep by default (0 to 3). Each is written once per document, so loops end; deeper links
  show the title only. A document takes at most 50 linked entries and 50 linked assets.
- A linked entry of a content type that was **not** chosen gives the value of its display field and
  nothing else: none of its other fields, and its own links are not followed. Without such a value,
  or when its content type cannot be read, it gives nothing. A page built from section types needs
  those types chosen too (they then also become documents of their own).
- A linked asset shows as its title. While assets are not synced, an asset without a title shows
  nothing (not even its file name).
- A change of the chosen types changes the affected documents on the next sync.
- **Assets** (optional, off by default): files of the chosen types (pdf, docx, txt, md, csv, json)
  up to the size limit. All assets of the environment, not only linked ones.
- **Language**: the default language, one chosen language (with Contentful's fallbacks), or `*`
  for all languages of each entry. With `*`, an asset is taken in the default language only.
- Drafts and unpublished content are never read (Delivery API).

## Setup at Contentful

1. Open [Settings, API keys](https://app.contentful.com/deeplink?link=api) and add an API key.
2. Give the key access to the one environment to sync.
3. In Rudix enter the space ID, the environment ID (usually `master`), the region (`us`, or `eu`
   for EU data residency), and the **Content Delivery API** access token. Not the Preview token and
   not a management token.
4. Choose the content types.

The Delivery API key can only read published content, so there are no scopes to choose. OAuth is
not used: Contentful's OAuth gives Management API access, which also reads drafts and is broader.

## Access

The Delivery API does not say which people may read an entry. Published content is often on a
public website, but the key does not prove it (the same content may feed an intranet or an app
behind a sign-in). So everything is `unknown`, which is closed. An administrator can turn on **All
members may read this content**; then every item is readable by all members of the Rudix
organization, also the titles of linked entries whose type was not chosen. The change applies with
the next sync.

## How changes are found

- A full sync lists each content type with cursor pagination.
- Each later run first reads removed and unpublished entries and assets from the Sync API,
  subscribed to deletions only (`initial=true&type=Deletion`). Twenty or more at once are not
  applied directly: a full pass runs, guarded by the engine. The reference says that this list holds
  content of all environments, so each removal is checked in the chosen environment first. What is
  still published there stays, and a full pass follows.
- Then it compares the number and newest `sys.updatedAt` of entries and assets and the content
  model. Only if something differs, it lists everything again; unchanged documents are not
  embedded again.
- A full pass also follows when more is gone than the list says (for example after an environment
  alias names another environment), when an asset changed to a file that is not taken, and after any
  change if the environment offers no Sync API position.

The Sync API is not used for changed content: it returns all languages at once, cannot combine a
content type filter with deletions, and does not return an entry when an entry linked into it
changes.

## Hosts and limits

- API: `cdn.contentful.com` or `cdn.eu.contentful.com`. The token goes there only.
- Files, without the token: `assets.`, `images.`, `downloads.`, `videos.ctfassets.net`, or the same
  with `.eu.` for EU connections. Embargoed assets (`*.secure.ctfassets.net`) are left out.
- Rate limit: 55 uncached requests per second by default; on HTTP 429 the connector waits the
  seconds in `X-Contentful-RateLimit-Reset`.
- Entries are asked for without their linked entries (`include=0`); those are read by id, once.
- One answer is at most 7 MB; larger pages are asked again with fewer entries.

## What the tests cannot prove

Tests use a simulated space written from the documentation. They do not show how the real service
orders cursor pages, how quickly its CDN shows a publication, or how large real rich text is.

## Not verified

These could not be checked in an official page and need one run against a real space:

- Whether the Sync API works in environments other than `master` (some SDK guides say it does
  not). The connector then falls back to full passes.
- The exact answer for a too large response (`Response size too big`, taken from community
  reports).
- The file hosts of EU spaces other than `images.eu.ctfassets.net`.
- Whether the list of removals of an environment holds only that environment, and whether a removal
  names its id in the row or in `sys`. Both shapes are read.
- Whether an alias can be recognised when the new environment has more entries than the old one.
  Entries that only the old one had then stay until the next regular full pass.
- Cursor pagination together with `order=sys.createdAt`, and the direct link to the API key page.
- Contentful's developer terms on storing, indexing, or AI use of content by a third party could
  not be retrieved. Check them before offering the connector to customers.

## Sources

- <https://www.contentful.com/developers/docs/references/content-delivery-api/>
- <https://contentful.com/developers/docs/references/content-delivery-api/overview.md>
- <https://www.contentful.com/developers/docs/references/content-delivery-api/synchronization/>
- <https://www.contentful.com/developers/docs/concepts/sync/>
- <https://www.contentful.com/developers/docs/references/content-delivery-api/links/>
- <https://www.contentful.com/developers/docs/references/content-delivery-api/locales/>
- <https://www.contentful.com/developers/docs/references/content-delivery-api/assets/>
- <https://www.contentful.com/developers/docs/concepts/rich-text/>
- <https://contentful.com/developers/docs/platform/technical-limits.md>
- <https://www.contentful.com/developers/docs/platform/eu-data-residency/>
- <https://www.contentful.com/developers/docs/references/errors/>
