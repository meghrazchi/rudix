# Google Drive Connector

Read-only sync of Google Drive files. Provider key: `google_drive`.

## What is synced

All files that the signed-in account can open, or only those below the chosen folders, with all
subfolders:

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
   project, enable the Google Drive API, and set up the consent screen with the scope below.
2. Create an OAuth client of type **Web application** with the redirect URI
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
3. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `google_drive`.
4. The status **Testing** is enough for a check with test users. The scope needs a review by Google
   before other people can use the app.
5. Connect in Rudix with an account that can open only what should be synced.

## Scopes

| Scope | Why |
|---|---|
| `https://www.googleapis.com/auth/drive.readonly` | List and read files, and follow changes. It cannot change anything |
| `https://www.googleapis.com/auth/drive.metadata.readonly` (optional) | Not asked for by default, and not needed beside the first one |

Offline access is requested, so a refresh token is kept. Disconnecting gives the token back to Google.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `folder_ids` | empty | Only these folders and everything below them. The id is the last part of the folder's address. Empty means every file the account can open |
| `include_shared_drives` | off | Also sync the files of shared drives the account can open. A folder in a shared drive can be chosen by its id without this |

## Sync and deletions

- After the first full pass Rudix reads the change log of the account. New, changed, renamed, and
  moved files arrive with the next sync.
- A file that is deleted, put into the trash, moved out of the chosen folders, or no longer shared with
  the account is removed with the next sync.
- A changed selection, or a shared drive that is gone, starts a full pass.
- When Google says that it could not search every shared drive, the run stops and removes nothing.
  Choose single folders then.

## Access

**The connector does not report who may open a file in Google Drive.** In Rudix this means:

- New connections do not enforce the sharing settings of Drive. Everybody in the organization whose
  role may view documents can find the synced files, also those who cannot open them in Drive.
- The sharing entries that Google returns are kept with the item for information. They give nobody
  access and take none away.
- Decide with collections and access rules who may use the content
  ([Authorization system](../22_AUTHORIZATION_SYSTEM.md)). Sync only folders that all these people
  may read, and use one connection for each group of readers.
- Do not set the connection to `enforced`: no readers are known, so only owners, admins, and
  the person who connected it could still use the files.

A change of the sharing in Drive therefore changes nothing in Rudix, unless the signed-in account
itself loses the file.

## Limits

- A file over 100 MB is not read.
- Rate limits of Google are waited for, then the sync goes on where it stopped.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). They cannot show how a
real account with many shared drives behaves, what Google's review of the scope asks for, or its real
limits. The [live check](./LIVE_CHECK.md) helps with one account of your own.

## Provider pages

- [Changes](https://developers.google.com/workspace/drive/api/guides/manage-changes)
- [Export formats](https://developers.google.com/workspace/drive/api/guides/ref-export-formats)
- [Errors](https://developers.google.com/workspace/drive/api/guides/handle-errors)
