# Figma Connector

Read-only sync of the text and comments of Figma files. Provider key: `figma`.

**Clear the terms before offering it.** Figma's
[folder documentation](https://developers.figma.com/docs/rest-api/folders-types/) says that Figma
"does not permit companies to index or ingest Figma files that belong to other companies". The
connector is therefore for an installation whose operator syncs the files of its **own** Figma
organization. A service that syncs files of its customers needs written permission from Figma. The
[Acceptable Use Policy](https://www.figma.com/legal/aup/) also restricts indexing, and section 4f of
the [Developer Terms](https://www.figma.com/legal/developer-terms/) asks that integrations let data
flow both ways, while this connector only reads.

## What is synced

- One text document (`cloud_file`) per file: the name of the file, its pages, the names of the
  frames, sections, and components directly on a page or in a section, and the text of all visible
  layers, sticky notes, shapes, connectors, and table cells. The text is in reading order: row by
  row, each row from left to right; auto layout and tables keep their own order.
- One document (`thread`) per file with comments: all comments and replies by time, with the
  display name of their authors. It is separate, so a new comment does not need another read of the
  file, which Figma limits most.
- Folders (`folder`, called projects before), with subfolders, without content of their own.

Not synced: hidden layers, images, branches, variables, versions, reactions, and whether a comment
is resolved.

## Setup at Figma

1. Open [My apps](https://www.figma.com/developers/apps) and create an OAuth app that belongs to
   your team or organization.
2. Add the redirect URI `https://<your-domain>/api/v1/connectors/oauth/callback` under **OAuth
   credentials**.
3. Under **OAuth scopes**, select the five scopes below.
4. Publish the app as **Private**. Public apps cannot use `folders:read`, so an app works only for
   people of the team or organization it belongs to.
5. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `figma`.

Sign in with an account that has a **Dev or Full seat** and can open the teams to sync. Figma lets
View and Collab seats read about 20 files a month, which is too little for a sync.

## Scopes

| Scope | Why |
|---|---|
| `folders:read` | List the folders of a team and their files |
| `file_content:read` | Read the text of a file |
| `file_comments:read` | Read comments |
| `file_metadata:read` | The name of a file, for the document with its comments |
| `current_user:read` | Tell a lost sign-in from a missing permission; Figma answers 403 to both |

## Settings

| Setting | Meaning |
|---|---|
| `sources` | Teams and folders. Figma has no call that lists teams, so paste the link of the team page (`https://www.figma.com/files/.../team/<number>/...`) into the search box, then choose the whole team or some folders |
| `include_comments` | Default on (advanced) |

## Sync and deletions

- Every run reads the file list of every chosen folder. Its `last_modified` and the name decide
  whether a file is read again; an unchanged file costs no call of its own. Figma has no change log.
- Edits, new files, renames, moves, and deletions arrive with the next run.
- A new comment does not change `last_modified`. A normal run asks for the comments of new files and
  of files changed in the last 30 days; comments on older files arrive with the next full pass
  (`CONNECTOR_SYNC_FULL_PASS_DAYS`).
- A chosen team or folder that is missing or closed stops the run, and nothing is removed. A
  subfolder that is missing or closed is left out, and its files are removed.
- A run that misses at least 20 entries and half of all asks for a full pass, where the general
  protection against mass deletion applies.
- The cursor holds ids of folders and files only.

## Access

Everything is `unknown`, which is closed. The API tells the role of the signed-in person
(`role`), the kind of link sharing (`link_access`), and the audience of a folder
(`sharing_audience_control`), but not who was invited to a file, folder, or team. An open link or
folder audience is not used either: files can have rules of their own, and guests are not told
apart. New connections follow the permissions of the source, so nobody can search the files until an
administrator decides about the access of the connection.

## Limits and errors

| Limit | Value |
|---|---|
| Files and folders per connection | 6,000 together |
| Answer for one file | 24 MB; larger files are read page by page, at most 100 pages |
| Text of one page, of one file | 300,000 and 2,000,000 characters; the document says when it was cut |

- Figma counts calls per person, app, and plan of the file. Dev and Full seats: 10 to 20 files and
  25 to 100 lists or comment calls a minute, depending on the plan; Figma publishes the
  [current numbers](https://developers.figma.com/docs/rest-api/rate-limits/). The first sync of
  1,000 files takes an hour or more. The connector waits as long as `Retry-After` says.
- A 403 is checked with one call to `/v1/me`: when that is refused too, the sign-in has ended.
- 5xx, timeouts, and unreadable answers are retried.

## Known limits

- Figma keeps one access token per person and app: a refresh for one connection ends the token of
  another connection of the same person. That one then refreshes itself.
- Figma documents no call to give a token back. After disconnecting, remove the app in the Figma
  account settings as well.
- Figma for Government (`api.figma-gov.com`) is not supported.

## What the tests cannot prove

The tests use handwritten answers. They cannot show:

- whether `/v2` folder calls work on plans without nested folders. The changelog introduces them
  for plans that have them, and calls the `/v1` project calls deprecated for all;
- that a refresh works at `/v1/oauth/token`. The changelog of May 2025 asks for this address, the
  page about OAuth apps still names `/v1/oauth/refresh`;
- whether a rename changes `last_modified` (the name is compared as well), which files Figma refuses
  as too large, the behaviour of Slides, Buzz, Sites, and Make files, and real rate limits;
- that the links to folders (`/files/project/<id>`) keep working; Figma does not document them.

## Provider pages

- [Folders](https://developers.figma.com/docs/rest-api/folders-endpoints/),
  [files](https://developers.figma.com/docs/rest-api/file-endpoints/),
  [node types](https://developers.figma.com/docs/rest-api/file-node-types/),
  [comments](https://developers.figma.com/docs/rest-api/comments-endpoints/)
- [OAuth apps](https://developers.figma.com/docs/rest-api/oauth-apps/),
  [scopes](https://developers.figma.com/docs/rest-api/scopes/)
- [Rate limits](https://developers.figma.com/docs/rest-api/rate-limits/),
  [errors](https://developers.figma.com/docs/rest-api/errors/),
  [changelog](https://developers.figma.com/docs/rest-api/changelog/)
- [OpenAPI description](https://github.com/figma/rest-api-spec)
