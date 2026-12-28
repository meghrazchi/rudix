# Web pages

Read-only connector for the pages of one public website. Provider key `web_pages`, package
`backend/app/domains/connectors/providers/web_pages/`. There is no provider API and no sign-in.

## What is synced

- The HTML pages the website lists. An administrator gives one address:
  - **a sitemap** (the address ends with `.xml` or `.xml.gz`): the pages in it, also through an index;
  - **a website**: the sitemaps named in `robots.txt`, else `/sitemap.xml`. When there is none, the
    start page and the pages it links to directly. Links on those pages are not followed.
- An address with a path stands for that part: `https://www.example.com/docs` is read as `/docs`
  and everything below it.
- Of each page the title and the main text: the `main` part, or the only `article`, or everything
  without menus, header, and footer. Hidden parts are left out. Scripts are never run, so a page
  that is built by a script in the browser has no text here and is left out.
- Not synced: PDF and other files, images, pages on other hosts (also other subdomains), and pages
  that ask for a sign-in.

## Setup

1. Add **Web pages** and enter the address. Only `https` is read.
2. Rudix reads `robots.txt`, the sitemap, and one page before it stores anything.

Only add a website whose content your organization may use. Public does not mean free to copy: the
terms of the website, copyright, and reservations against text and data mining still apply. Rudix
follows `robots.txt` and `noindex`, but does not read terms or other reservations.

| Setting (advanced) | Default |
|---|---|
| Section: only pages below this path, such as `/docs` | what the address stands for |
| Largest number of pages (at most 2,000) | 500 |

## Access

Everybody in the organization can read every page. Rudix asks as a stranger: no sign-in, no key, no
cookie, only public network addresses. A page that answers 401 or 403, or forwards to a sign-in
page or another host, is not read, and is removed when it was there before.

One case looks public and is not: a website that opens only for certain network addresses and lists
the address of your Rudix server. Do not connect such a website.

## Rules for robots

- `robots.txt` (RFC 9309) for the name `RudixBot`, else for `*`: longest rule wins, `*` and `$`
  work. No `robots.txt` (4xx) allows everything; a server error allows nothing and the sync waits.
- `noindex` and `none` for `robots` or `rudixbot`, as a meta tag or as `X-Robots-Tag`: the page is
  left out. `nofollow` is followed for links. `noarchive`, `nosnippet`, and `unavailable_after` are
  not used.
- User agent: `RudixBot/1.0 (reads public pages for document search)`. It names no customer.
- One request at a time, half a second apart. `Crawl-delay` is followed up to 30 seconds between
  pages. A 429, or 503 with `Retry-After`, makes the sync wait as long as the website says.

## How changes arrive

- Every sync reads the sitemap again. New pages are read. A known page is passed over when its
  `lastmod` is more than two days older than the last sync. Every other page is asked for with
  `If-None-Match` and `If-Modified-Since`.
- Only a different title or text is a change. A website that puts the time or random text into the
  main part of its pages changes with every sync.
- Full passes read every page without conditions, so a wrong `lastmod` or ETag is made good then.
- **Removed pages** go one sync later: a sync that misses a page asks for a full pass, which asks for
  each missing page again. It is removed when it is gone (404, 410), closed, forwards elsewhere,
  or is not in a completely read sitemap any more. A sitemap with a part on another host is not
  read completely.
- Without a sitemap, a page that is not linked any more stays until it is gone itself.
- **Nothing is removed** when the website does not answer, `robots.txt` or the sitemap cannot be read,
  the list is empty, or none of its pages can be read. When at least 20 pages and half of all are
  missing, a second full pass has to agree. Page errors (5xx), pages that are too large, and pages
  without text leave the stored text as it is. When at least ten pages and more than half of the
  website answer with errors, the sync takes it for an outage and tries again later.
- Another address on "connect again" replaces the pages of the first website.

## Limits

| What | Limit |
|---|---|
| Page | 5 MB, 1,000,000 characters of text |
| `robots.txt` | first 512 KB; more than 5,000 rules close the website |
| Sitemap | 10 MB unpacked (the protocol allows 50), 50 files, 3 levels |
| Address | 2,048 characters, about 750 bytes without the escapes of other scripts |
| Redirects | 5, on the same host |
| One answer | 45 seconds; 20 without any byte |
| Listing the website | 120 seconds |

When a sitemap has more pages than the setting allows, the first ones in its order are read.

## Security

- Every request, also after a redirect and for every address from a sitemap, goes through the shared
  egress guard (`app/core/egress_guard.py`): the host is resolved, refused when any address is not
  public, and the connection goes to the checked address, so a name cannot change in between.
- Refused: other hosts, `http` (read as `https`), any port but 443, names or passwords in the
  address, and paths with hidden `..`.
- Compressed answers are unpacked with a limit. XML with a document type is refused; entities and
  network access are off.
- The text is untrusted like every document: it can hold instructions for a language model.
- Errors and logs name no address. Item ids are the encoded address.

## What the tests cannot prove

The tests use a pretend website, never a real one. Not proven: how firewalls and bot protection of
real websites answer (many refuse unknown robots with 403, which looks like a closed page), how good
the main text is on real layouts, and TLS to a checked address against real servers.

## Not verified

- `Crawl-delay` is in no standard; its meaning is taken from common use.
- Whether a website wants AI use of its text: there is no agreed signal that Rudix reads.

## Sources (checked 2026-12-27)

- Sitemaps: <https://www.sitemaps.org/protocol.html>
- robots.txt: <https://www.rfc-editor.org/rfc/rfc9309.html>
- Conditional requests: <https://www.rfc-editor.org/rfc/rfc9110.html> (section 13.1)
- Robots meta tag and `X-Robots-Tag`:
  <https://developers.google.com/search/docs/crawling-indexing/robots-meta-tag>
