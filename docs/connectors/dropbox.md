# Dropbox Connector

Read-only sync of chosen Dropbox folders. Provider key: `dropbox`.

## What is synced

- Files (`cloud_file`) below the chosen folders, recursively: PDF, DOCX, TXT by default;
  MD, CSV, and JSON when selected. Larger than the size limit, empty, non-downloadable
  (for example Paper documents), and symlinked files are skipped.
- Folders (`folder`), without content of their own.

## Setup at Dropbox

1. Open the [App Console](https://www.dropbox.com/developers/apps) and create an app with
   **Scoped access** and **Full Dropbox** access.
2. On **Permissions**, enable the scopes below. Add the redirect URI
   `https://<your-domain>/api/v1/connectors/oauth/callback` on **Settings**.
3. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `dropbox`.
4. A new app is in development status. Dropbox limits the number of linked accounts until
   the app has production approval; apply early for a multi-customer deployment.

## Scopes

| Scope | Why |
|---|---|
| `account_info.read` | Who connected, their verified address, the team root |
| `files.metadata.read` | List folders and follow changes |
| `files.content.read` | Download allowed files |
| `sharing.read` | Members of shared folders and files, verified member addresses |
| `groups.read` (optional) | Group members; team admin connections only |
| `team_data.member` (optional) | Act as the admin with a team token |
| `team_info.read` (optional) | Find the admin who connected |

Sign-in asks for offline access (`token_access_type=offline`), so a refresh token is kept.

## Settings

After signing in, a user picks folders from a list and is done.

| Setting | Meaning |
|---|---|
| `folders` | Picked from the top-level folders (stored as ids, which survive renames); paths such as `/Team/Docs` are accepted too. The whole Dropbox cannot be chosen |
| `file_types` | Default `pdf`, `docx`, `txt`; also `md`, `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25 |
| `include_team_spaces` | Default off. On a team space account, paths start at the team space root |

A connection whose granted scopes include `team_data.member` is treated as a team admin's:
calls act as that admin, and group members can be read. The setup screen asks only for the
default scopes, so such a connection has to request the three team scopes itself
(`requested_scopes` on the connect API).

## Sync and deletions

- The full pass uses `files/list_folder` (recursive) and `list_folder/continue`; later runs
  continue from each folder's cursor.
- Items are identified by Dropbox file id, so renames and moves keep the item. Change
  detection uses `content_hash` and `rev`, without downloading.
- Dropbox reports a deletion only as a path, and a deleted folder as one entry. A run that
  sees one asks for a full pass, so the items disappear with the **next** run. A file that
  stops being eligible (renamed type, too large) is removed at once.
- An expired cursor (`reset`), changed settings, a changed team root, and changed sharing
  list the folders again and ask for a full pass.
- A chosen folder that Dropbox reports as not found holds nothing: its items are removed.
  A mistyped path therefore syncs no files.
- The cursor holds Dropbox cursors, digests, and the ids of files with their own members.
  No names, no people, no text.

## Access

| Item | Access |
|---|---|
| In no shared folder | `restricted` to the connected person |
| In a shared folder | `restricted` to the members of the innermost shared folder |
| File with its own members | Those members in addition |
| Members unreadable, traverse-only or no-access folder | `unknown` (closed) |

- Nothing is `public_in_source`. A shared link does not make a file public.
- Pending invitees are not readers. `traverse` is not read access. Disabled accounts are
  left out. An address is used only when Dropbox says it is verified. Others can link their account
  (Profile, Linked accounts); that sign-in asks only for `account_info.read`, without offline access.
- Groups are sent by id. Their members can be read only by a team admin connection; with a
  personal connection group members have no access in Rudix.
- Permission changes do not appear in file listings. Each later run first re-reads the list
  of shared folders, the members of each shared folder seen, and of each file with its own
  members, and re-reads the folders when something differs. A person added to a file that
  had no members of its own is picked up only when the file changes (too narrow, not too
  wide).

## Limits and errors

429 uses `Retry-After`, or `retry_after` from the `too_many_requests` body. 401 asks for a
new sign-in (or reports a missing scope), 403 is a permission error, 5xx, timeouts, and a
stale team root are retried.

## Known limits

- In a busy Dropbox most runs after a deletion or move are full passes. They read metadata
  only; unchanged files are not downloaded again.
- Disconnecting revokes the access token at Dropbox (and with it the refresh token). If the
  access token has already expired, the user removes the app in Dropbox settings.
- Many files with their own members make the permission check of each run slow.

## What the tests cannot prove

The tests use handwritten answers. They cannot show that real Dropbox reports every child
of a moved folder, whether `list_folder_members` by id includes all inherited members
(a missing one is denied, not widened), which members a real team space returns, or the
behaviour of real rate limits and team tokens.

## Provider pages

- [HTTP API spec](https://github.com/dropbox/dropbox-api-spec) (files, sharing, team,
  users, auth; routes, scopes, and fields)
- [OAuth guide](https://docs.dropboxapi.com/dropbox-api/docs/oauth)
- [Authentication types](https://docs.dropboxapi.com/dropbox-api/docs/auth-types)
- [Detecting changes](https://docs.dropboxapi.com/dropbox-api/docs/detecting-changes)
- [Team files](https://docs.dropboxapi.com/dropbox-api/docs/team-files)
- [Team endpoints](https://docs.dropboxapi.com/dropbox-api/api-reference/business-endpoints/overview)
- [Error handling](https://docs.dropboxapi.com/dropbox-api/docs/error-handling)
- [Developer guide](https://www.dropbox.com/developers/reference/developer-guide) (production
  approval)
