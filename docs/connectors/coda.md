# Coda Connector

Read-only sync of chosen Coda docs and folders. Provider key: `coda`. Coda is now also called
Superhuman Docs; the API is at `https://docs.superhuman.com/apis/v1`.

## What is synced

- Canvas pages (`wiki_page`): title, subtitle, and the lines of the page as plain text.
- Rows of tables (`record`), one document per row: doc, table, and every filled column by name.
- A chosen folder includes its docs and the docs of its subfolders.

Not synced:

- views (they show rows of a table again), buttons, and empty rows;
- synced pages (they show another doc, with other readers) and embedded pages;
- comments, images, files, formulas outside tables, and automations;
- docs that Coda marks as larger than its API serves;
- docs in a folder that the owner of the token never opened: Coda's doc list leaves them out.
  Docs chosen one by one are read by id and are not affected.

Hidden pages and hidden columns are synced: every reader of a doc can show them.

## Setup at Coda

1. Sign in with an account that can open everything to sync. A separate account works well.
2. Open [coda.io/account](https://coda.io/account), "API settings", and generate an API token.
3. Restrict the token to **read access**. A token restricted to one doc or one table cannot list
   docs and folders, so do not restrict it to an object.
4. Enter the token in Rudix and choose the docs and folders.

There is no OAuth sign-in for Coda's REST API that a third party can register.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| Docs and folders | none | What to sync, at most 50 choices and 2,000 docs |
| Include table rows (advanced) | on | Off syncs pages only |
| Workspace ID (advanced) | the token's workspace | `ws-...`, for docs of another workspace |

One connection reads one workspace. A chosen doc or folder of another workspace ends the run.

## Why not the page export

Coda can export a page as Markdown. That export starts with a POST, which a read-only token may
not call, and the file is read from a download address. Rudix reads the page content endpoint
instead: GET only, one host, and the token is never sent anywhere else. The price is plain text:
links, bold type, and tables drawn inside a page's text are not kept as Markdown.

## Who can read

All pages and rows of a doc have the readers of the doc, from its permission list.

| Entry in Coda | In Rudix |
|---|---|
| A person (email) | that address |
| The doc owner | that address |
| Domain | the members of the workspace with that domain |
| Workspace | the members of the workspace |
| Coda group | nobody: the API lists no members of a group |
| Anyone with the link, published doc | adds nobody |
| Level `none` for a person, group, domain, or workspace | that entry is removed, and all group, domain, and workspace entries of the doc do not count |

An address opens documents only to the Rudix member it belongs to. Coda does not say through this
list whether an address is verified.

- Guests and people outside the workspace are readers only when the doc names their address.
- When the permission list cannot be read, the doc is `unknown`, which is closed.
- When the workspace member list cannot be read, the group is left as it was, and after 7 days
  without a read it is emptied by the sync engine.
- The readers are read again when a text is downloaded; only people allowed both times get it.

## Changes and deletions

Coda has no list of changes. Every run lists all chosen docs, their pages, and all rows; a page's
text is downloaded only when the page changed. Edits, new items, and permission changes arrive
with the next sync. Deletions, and docs moved out of a folder, are removed by the next full pass
(every other run), behind the guard of the sync engine against mass deletions.

Coda lists the docs of a folder by their latest activity, so a doc that somebody opens meanwhile can
slip past. A full pass therefore asks for every missing item by id and removes it only when it is
deleted, closed to the token, or not in a chosen doc or folder any more. One full pass stops
asking after `CONNECTOR_SYNC_MISSING_CHECKS_PER_RUN` items (200) that still exist; the rows of a
deleted table do not count and leave together.

A doc or folder that was deleted, or that the token may not read any more (403), is left out and the
others go on; what was synced from it is removed by full passes, item by item. When none of the choices can
be read, or the pages, tables, or rows of no doc at all, the token lost its access: the run ends and
nothing is removed. When Coda does not serve a doc or table for another reason (400, or an answer
over 20 MB for a single row), the rest is synced, and the full pass ends with an error so that
nothing is removed.

## Limits

Per user, over all docs ([rate limiting](https://docs.superhuman.com/developers/apis/v1)):
100 reads per 6 seconds, and 4 doc lists per 6 seconds. Rudix keeps a distance between lists and
waits as long as Coda says after a 429. A new or changed row costs two calls or more and a page
four or more, so a first sync of large tables takes a while (10,000 rows: at least 20 minutes).

## Terms

The [Developer Terms](https://coda.io/trust/developer) allow use of the developer platform under
a revocable license, require that data of end users is used only as the terms and the privacy
policy permit, and forbid calls that no request of a user or of the application drives. The page
names no rule about indexing or AI use of a customer's content. It refers to developer guidelines
that were not found, so have the terms checked before offering this connector to customers.

## Not verified

- Whether the permission list of a doc contains people who have access only through its folder.
  When it does not, those people see less in Rudix, never more.
- What the level `none` means; Rudix treats it as taking access away.
- Whether the workspace member list needs an admin's token. Without it, domain and workspace
  entries open nothing.
- Whether page-level sharing or locking in newer Coda versions hides pages from readers of a doc.
  The API describes no page permissions.
- Whether tables inside a page's text also appear in the page content endpoint.
- Whether a page's "updated at" time changes for every kind of edit.

## What the tests cannot prove

Tests run against a simulated service written from the
[API reference](https://docs.superhuman.com/developers/apis/v1) and the
[OpenAPI file](https://docs.superhuman.com/apis/v1/openapi.json). They cannot prove the real
permission lists, the text of real pages and cells, how long page tokens live, or the real limits.
