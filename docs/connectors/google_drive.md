# Google Drive Connector

Read-only sync of Google Drive files. Provider key: `google_drive`.

## What is synced

The chosen shared drives and folders with all subfolders:

| In Google Drive | Read as |
|---|---|
| Google Docs, Google Slides | Text |
| Google Sheets | CSV |
| Google Drawings | PDF |
| Google Apps Script | JSON |
| PDF, DOCX, TXT, CSV, and JSON files | The file, up to 100 MB |

Folders are stored as items without text.

**Not synced:**

- Other file types, for example Excel, PowerPoint, Markdown, and images. They appear as items, but
  their text cannot be searched.
- Shortcuts, Google Forms, and files in the trash.
- Comments and earlier versions.
- Files that Google does not allow to be downloaded or exported, for example because they are too
  large to export.

## Setup at Google

1. In the [Google Cloud console](https://console.cloud.google.com/apis/credentials), choose a
   project, enable the Google Drive API, and set up the consent screen with the scopes below.
   To read the members of groups, enable the Admin SDK API too.
2. Create an OAuth client of type **Web application** with the redirect URI
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
3. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `google_drive`.
4. The status **Testing** is enough for a check with test users. The scope needs a review by Google
   before people outside your organization can use the app.
5. Connect in Rudix with an account that can open only what should be synced **and may edit there**:
   Contributor, Content manager, or Manager in a shared drive, Editor of a folder. Google shows the
   sharing of a file only to people who may edit it. Whatever this account can only read is synced
   but stays closed for members.

## Scopes

| Scope | Why |
|---|---|
| `https://www.googleapis.com/auth/drive.readonly` | List drives, folders, and files, read them and their sharing, and follow changes. It cannot change anything |
| `https://www.googleapis.com/auth/admin.directory.group.member.readonly` (optional) | Members of Google groups |
| `https://www.googleapis.com/auth/admin.directory.user.readonly` (optional) | People of a domain, for files that the whole domain can find |
| `https://www.googleapis.com/auth/drive.metadata.readonly` (optional) | Not asked for, and not needed beside the first one |

The two Directory scopes are asked for only when the box **Also read the members of Google groups**
is ticked before the sign-in. They work only for an account that an administrator of Google Workspace
allowed to read groups and users. Without them everything else works, and files shared only with a
group or a domain stay closed.

Offline access is requested, so a refresh token is kept. Disconnecting gives the token back to Google.

## Settings

After signing in, an admin picks shared drives and folders from a list with a search by name. The list
shows My Drive, the shared drives, and the folders at the top of My Drive; a search finds folders at
every level, with the name of their shared drive.

| Setting | Default | Meaning |
|---|---|---|
| `folder_ids` | must be chosen | The chosen shared drives and folders, with everything below them. Ids typed in earlier stay valid |
| `include_shared_drives` | off | Only for older connections without a choice, which sync everything the account can open: also the files of all shared drives the account is a member of |

## Sync and deletions

- After the first full pass Rudix reads the change log of the account and that of every shared drive
  in the selection. New, changed, renamed, and moved files arrive with the next sync.
- A file that is deleted, put into the trash, moved out of the chosen places, or no longer shared with
  the account is removed with the next sync.
- When a folder is changed, moved, or shared anew, its content is listed again in the same sync.
- A changed selection, a folder in the trash, a chosen place that is gone, a shared drive that is new
  or gone, changed restrictions of a shared drive, and a sign-in with another Google account need a full pass, which is the sync after the one
  that notices it. It reads names and sharing again, but no unchanged document.
- When none of the chosen places can be opened any more, the sync stops with a message and removes
  nothing.
- When Google says that it could not search every shared drive, the run stops and removes nothing.
  Choose single drives or folders then.

## Access

Each file goes only to the people Google names for it. Permissions that come from a folder or from the
shared drive count like those of the file itself.

| Sharing in Google Drive | In Rudix |
|---|---|
| A person with any role from Viewer to Owner | That person, by address |
| A member of the shared drive | That person |
| A group | Its active members, also of groups inside it. Without the optional scope: nobody |
| Everyone in a domain can find the file | The active people of that domain. Without the optional scope: nobody |
| Anyone with the link, or anyone in the domain with the link | Nobody: a link names no reader |
| Public on the web and found by search | Every member who may use the source |
| A folder with limited access | Only the people added to it, its owner, and the managers of the drive |
| A shared drive only for its members | Only members of the drive |
| A shared drive only for the own domain | Only people with the domain of the connected account |
| Access with an end date | Nobody, because Google does not promise to tell when it ends |
| The sharing is not shown, or cannot be read | Nobody but owners, admins, and the person who connected the account |

- A person is found by the verified address of the Rudix account. Other addresses of the same person
  at Google (aliases) are not known, so sharing with an alias gives no access. The address also
  joins the lists of Drive and of the groups, which have different ids for the same person.
- The readers are read again together with a new text, so the text does not go to people who lost
  access in between.
- **Changed sharing** of a file or folder arrives with the next sync, without reading the document
  again. Google reports it for every file of a shared drive; in My Drive Rudix lists the folder again,
  also when a folder above a chosen one is shared differently. Changed restrictions of a whole shared
  drive arrive with the sync after the next one.
- **Changed groups** are read in every sync. When a group cannot be read for 7 days
  (`CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS`), its members lose access.

## Upgrade of older connections

Connections from before this version keep their settings and their documents, and nobody gains or loses
access by the update:

1. The next sync notices that a full pass is needed, and the one after it is that full pass. It stores
   the readers of every file and downloads no unchanged file.
2. The connection still only records the readers (policy `record_only`). Who may see its documents is
   decided by collections and roles, as before.
3. Look at `GET /connectors/{id}/source-access`: it shows how many files are open, limited, or unknown,
   and how many groups were never read. Many unknown files mean that the connected account may only read
   them; give it the right to edit, or connect another account.
4. Switch to the sharing of Google Drive with `PUT /connectors/{id}/source-access` and the policy
   `enforced`. From then on members see only what Drive shows them.
5. To read groups, sign in again with the optional scopes: `POST /connectors/oauth/connect` with the
   `connection_id` and all wanted scopes in `requested_scopes`. Every later sign-in has to name them
   again. A new connection asks for them with the box on the setup page.

A connection that was already set to `enforced` was closed for members, because no readers were known.
It opens for the people named in Drive with that full pass. New connections start `enforced`.

A connection without a choice goes on syncing everything the account can open. As soon as something is
chosen, only that is synced and the rest is removed.

## Limits

- A file over 100 MB is not read.
- A file with more than 2,000 permissions stays closed.
- Of very large groups and domains only a part can be read in one sync (200 requests for each batch of
  groups); the others keep their members until they are read or 7 days are over.
- A shared drive of which the account is not a member, only a folder in it is shared, has no change log
  for this account. Changed sharing there may arrive only with the next full pass.
- Rate limits of Google are waited for, then the sync goes on where it stopped.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). They cannot show:

- that real change logs hold an entry for every file when a shared drive is shared anew;
- whether the log names every file when the connected account itself loses a folder of My Drive; if it
  names only the folder, the files leave with the next regular full pass;
- which entries a limited folder really has for people who only see its name;
- the names of member types and states in the Directory API: other values than `USER` and `ACTIVE` give
  no access;
- how a real account with many shared drives behaves, what Google's review of the scopes asks for, and
  its real limits.

The [live check](./LIVE_CHECK.md) helps with one account of your own.

## Provider pages

- [Changes](https://developers.google.com/workspace/drive/api/guides/manage-changes),
  [change logs of users and shared drives](https://developers.google.com/workspace/drive/api/guides/about-changes)
- [Sharing](https://developers.google.com/workspace/drive/api/guides/manage-sharing),
  [roles](https://developers.google.com/workspace/drive/api/guides/ref-roles),
  [folders with limited access](https://developers.google.com/workspace/drive/api/guides/limited-expansive-access)
- [Shared drives](https://developers.google.com/workspace/drive/api/guides/shared-drives-diffs),
  [fields of a permission](https://developers.google.com/workspace/drive/api/reference/rest/v3/permissions)
- [Members of a group](https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/list),
  [users of a domain](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list)
- [Export formats](https://developers.google.com/workspace/drive/api/guides/ref-export-formats)
- [Errors](https://developers.google.com/workspace/drive/api/guides/handle-errors)
