# Microsoft SharePoint / OneDrive Connector

Read-only sync of files in SharePoint document libraries and OneDrive, through Microsoft Graph.
Provider key: `microsoft-sharepoint-onedrive`.

## What is synced

The files of the chosen sites, libraries, drives, or folders, with all subfolders:

| File | Read as |
|---|---|
| PDF, TXT | The file |
| Word (DOCX) | PDF made by Microsoft; above 2 MB the file itself |
| PowerPoint (PPTX), Excel (XLSX), Markdown | PDF made by Microsoft, up to 2 MB |

Folders are stored as items without text.

**Not synced:**

- PowerPoint, Excel, and Markdown files above 2 MB, and other file types, for example images and the
  older formats DOC, XLS, and PPT. They appear as items, but their text cannot be searched.
- SharePoint pages, lists, news, comments, and earlier versions.
- Subsites of a chosen site. Choose each one you need.
- Messages in Microsoft Teams: they have [a connector of their own](./microsoft_teams.md).

## Setup at Microsoft

1. Register an app at **App registrations** in the
   [Microsoft Entra admin center](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade).
   The sign-in uses Microsoft's `common` address, so the app has to accept accounts of any
   organizational directory.
2. Add the web redirect URI `https://<your-domain>/api/v1/connectors/oauth/callback`.
3. Add the delegated Microsoft Graph permissions below. An administrator of the tenant has to consent.
4. Create a client secret and add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key`
   `microsoft-sharepoint-onedrive`.
5. Connect in Rudix with an account that can open only what should be synced, and fill in the
   settings. **Without a site, drive, or folder nothing is synced.**

## Scopes

| Delegated permission | Why |
|---|---|
| `Files.Read.All` | List and read files, and follow changes |
| `Sites.Read.All` | Find sites and their libraries |
| `offline_access` | Refresh token |

Rudix asks for no permission to write.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `site_ids` | empty | All libraries of these sites, each as `site:<site id>` |
| `drive_ids` | empty | Single libraries or OneDrive drives, each as `drive:<drive id>` |
| `folder_ids` | empty | Single folders, each as `folder:<drive id>:<folder id>` |
| `allowed_file_types` | empty | Only these types, as MIME type or ending such as `docx`; empty means all types above. `pdf` also matches every file that Microsoft turns into a PDF |
| `max_file_size_mb` | 250 | Larger files are left out. Rudix never takes a file above 100 MB from a connector |
| `permission_import_behavior` | `direct` | Keeps the permission entries of a file as information; `none` does not ask for them. Neither limits who finds a file, see Access |

Only the narrowest kind of choice counts: folders before drives, drives before sites. The ids are typed
in. [Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer) shows them:
`/sites/<host name>:/sites/<site name>` gives the id of a site, `/sites/<site id>/drives` its
libraries.

## Sync and deletions

- Rudix keeps a change position for each library or folder. New, changed, renamed, moved, and deleted
  files arrive with the next sync.
- A changed selection, a library that is gone, or a change position that Microsoft no longer accepts
  starts a full pass.

## Access

**The connector does not report who may open a file at Microsoft.** In Rudix this means:

- New connections do not enforce the permissions of SharePoint and OneDrive. Everybody in the
  organization whose role may view documents can find the synced files, also those who cannot open them
  at Microsoft.
- The permission entries that are read with `direct` are kept with the item for information. They
  give nobody access and take none away.
- Decide with collections and access rules who may use the content
  ([Authorization system](../22_AUTHORIZATION_SYSTEM.md)). Sync only libraries and folders that all these
  people may read, and use one connection for each group of readers.
- Do not set the connection to `enforced`: no readers are known, so only owners, admins, and
  the person who connected it could still use the files.

A change of permissions at Microsoft therefore changes nothing in Rudix, unless the signed-in account
itself loses the file.

## Limits

- With `direct`, each file costs one more request. `none` makes the first sync of a large library
  faster.
- Rate limits of Microsoft are waited for, then the sync goes on where it stopped.
- Microsoft offers no address that takes a token back. Disconnecting deletes the stored token in Rudix;
  to end the access at Microsoft too, remove the app under **Enterprise applications**.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). They cannot show how
Microsoft converts real files to PDF, which files a real tenant hides from the account, or its real
limits. The [live check](./LIVE_CHECK.md) lists what is needed for a test with a real tenant.
