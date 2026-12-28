# Box connector

Read-only. Indexes files and folders of the Box folders an admin chooses.

## What is synced

- Chosen folders with all subfolders. An empty list and folder `0` (the whole account) are
  refused.
- Files of type PDF, DOCX, TXT, CSV (and JSON when selected), up to the size limit. Box Notes,
  web links, comments, tasks, metadata, and older versions are not synced.
- Folders are stored as items without text.

## Setup at Box

1. An admin creates a **Custom App** with **User Authentication (OAuth 2.0)** in the
   [Developer Console](https://account.box.com/developers/console).
2. Set the redirect URI of this installation and enable the scopes below. A Box admin may need
   to approve the app for the enterprise.
3. Add the client id and secret to `CONNECTOR_OAUTH_CLIENTS` with provider key `box`.
4. Connect, sign in, and pick the folders. Under "Advanced": `file_types` (default `pdf, docx,
   txt, csv`) and `max_file_size_mb` (default 25, never above `MAX_UPLOAD_SIZE_MB`). The picker
   lists top-level folders and finds others by name. A folder id is the number at the end of its
   address, `https://app.box.com/folder/<id>`.

The connected account must be able to see the chosen folders, their collaborators, and, for
group access, the group memberships (usually a co-admin or a dedicated service user).

## Scopes and why

| Scope | Default | Why |
|---|---|---|
| `root_readonly` | yes | List folders, read file details, collaborations, events |
| `root_readwrite` | no | Box documents it as **necessary to download files**. Without it, expect downloads to fail with 403 and no text to be indexed. Request it at connect time and enable it on the app. Rudix sends only GET requests |
| `manage_groups` | no | Read group members. Without it, people who have access only through a group cannot see those items |

Box has no read-only scope that officially covers download, and no read-only group scope. Both
optional scopes are wider than reading, so an admin has to ask for them.

## Access rules

- Readers are the union of the accepted, unexpired collaborations of every visible ancestor
  folder, of the folder, and of the file, plus the item's owner.
- Roles that read: owner, co-owner, editor, viewer, previewer, viewer uploader, previewer
  uploader. `uploader` and unknown roles do not.
- Groups are sent by id and their members read with `fetch_group_members`. A group that cannot
  be read completely is left out; a deleted group has no members.
- Shared links (also `company` and `open`) never make an item public. No item is public.
- When any level's collaborations cannot be read, the item is `unknown` (closed).
- An account that is not allowed to see all collaborators gets a shorter list, never a longer one.
- Emails are the Box login of the user, and Rudix matches people by them. Box's documentation
  does not say that every login is verified; an enterprise admin controls the logins of managed
  users.
- People whose Box login differs from their address in Rudix can link their Box account (Profile, Linked
  accounts). Box has no scope for the account alone, so the consent page shows `root_readonly`; Rudix
  makes one call for the user id and gives the token back.
- A deactivated Box user who is still listed as a collaborator or group member is only left out
  when Box says so in that listing.
- Folder collaborations are remembered in memory for at most 10 minutes, per connection.
- Restrictions beyond collaborations (information barriers, Shield access policies) are not read.

## Changes

- A full pass walks the folders one listing page at a time. The cursor holds the walk, so a
  restart continues. Text is downloaded again only when the file's SHA-1 changes.
- A delta pass reads the `changes` user event stream. For a file event the current file is read:
  edits, moves in or out, trash, restore, and lost access follow from its state.
- The next run is a full pass after: a folder move, rename, copy, trash, or restore; any
  collaboration event; changed settings; a position older than 13 days (Box keeps user events
  for two weeks to two months) or refused by Box; no permission to read events; and always once
  every 24 hours, because collaboration expiry and some permission changes produce no event for
  the connected user. The delta run that decides this reads nothing and asks the engine for a
  full pass next time, so such a change arrives one sync interval later.
- Failed and rate limited downloads are retried by the engine.

## Limits

- Box allows 1000 API requests per minute per user. A full pass makes one request per folder
  listing page, one per folder for collaborations, and one per file that has collaborators.
  429 answers are honoured with `Retry-After`. A file Box is still preparing is tried again
  later.
- At most 100 chosen folders and 50 levels of nesting.
- Downloads go to `*.boxcloud.com` over HTTPS without the token.
- Box refresh tokens work once and expire after 60 days; Rudix stores the new one each time.

## What the tests cannot prove

Tests use a handwritten fake and no network. Not verified against real Box: that `root_readonly`
reads collaborations and events; which scope downloads and group memberships need; whether
`has_collaborations` and folder collaboration lists include inherited entries (the union above is
safe either way); event source shapes; download hosts other than `dl.boxcloud.com`; how Box
answers an expired stream position; and token refresh and disconnect against the real service.

## Sources

Checked on 2026-12-27.

- [Scopes](https://developer.box.com/guides/api-calls/permissions-and-errors/scopes)
- [Authorize](https://developer.box.com/reference/get-authorize/),
  [refresh tokens](https://developer.box.com/guides/authentication/tokens/refresh/)
- [Folder items](https://developer.box.com/reference/get-folders-id-items/),
  [marker paging](https://developer.box.com/guides/api-calls/pagination/marker-based)
- [Events](https://developer.box.com/reference/get-events/),
  [user events](https://developer.box.com/guides/events/user-events/for-user/)
- [Folder collaborations](https://developer.box.com/reference/get-folders-id-collaborations/),
  [file collaborations](https://developer.box.com/reference/get-files-id-collaborations/),
  [group members](https://developer.box.com/reference/get-groups-id-memberships/)
- [Download](https://developer.box.com/reference/get-files-id-content/),
  [rate limits](https://developer.box.com/guides/api-calls/permissions-and-errors/rate-limits/)

The Box developer terms about storing and indexing content were not reviewed; check them and
the [Fair Use Policy](https://www.box.com/legal/fairusepolicy) before a rollout.
