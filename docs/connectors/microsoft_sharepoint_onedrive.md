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
3. Add the delegated Microsoft Graph permissions below and choose **Grant admin consent**.
4. Create a client secret and add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key`
   `microsoft-sharepoint-onedrive`.
5. Connect in Rudix and pick sites, single libraries, or OneDrive from the list. The search looks for
   sites by name. Without a choice, a sync ends with "Choose what to sync first" and changes nothing.

**Which account signs in matters.** Microsoft shows all permissions of a file only to its owners;
anybody else sees [only those that apply to themselves](https://learn.microsoft.com/en-us/graph/api/driveitem-list-permissions?view=graph-rest-1.0).
Sign in with an account that owns the chosen sites. With another account, files stay closed to more
people than necessary.

## Scopes

| Delegated permission | Needed | Why |
|---|---|---|
| `Files.Read.All` | Required | List and read files and their permissions, and follow changes |
| `Sites.Read.All` | Required | Find sites and their libraries |
| `User.Read` | For readers | Name the organization and its verified domains, and link accounts |
| `User.ReadBasic.All` | For readers | The address of a person, to match them with a Rudix account |
| `GroupMember.ReadBasic.All` | For readers, **admin consent** | The [members of a group](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0) |
| `offline_access` | Recommended | Refresh token |

Rudix asks for no permission to write. It does not ask for `Sites.FullControl.All`, which Microsoft
requires to list the permissions of a site itself.

Without `GroupMember.ReadBasic.All`, files shared with a group stay closed to its members, and the
permission review of the connection says so. Consent is given once for the app; a person who is not an
administrator cannot sign in while that consent is missing.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `site_ids` | empty | The choice from the list: sites as `site:<site id>` with all their libraries, and single libraries or OneDrive as `drive:<drive id>` |
| `drive_ids` | empty | Libraries that are not in the list, each as `drive:<drive id>` |
| `folder_ids` | empty | Single folders, each as `folder:<drive id>:<folder id>` |
| `allowed_file_types` | empty | Only these types, as MIME type or ending such as `docx`; empty means all types above. `pdf` also matches every file that Microsoft turns into a PDF |
| `max_file_size_mb` | 250 | Larger files are left out. Rudix never takes a file above 100 MB from a connector |
| `permission_import_behavior` | `direct` | Reads who can open each file. With `none` it is not read, and files are closed when the connection follows the permissions of the source |

Only the narrowest kind of setting counts: `folder_ids` before `drive_ids`, `drive_ids` before
`site_ids`. The two typed in are under the advanced settings and are enough without a choice from the
list. [Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer) shows the ids:
`/sites/<host name>:/sites/<site name>` gives the id of a site, `/sites/<site id>/drives` its
libraries.

## Access

New connections follow the permissions of SharePoint and OneDrive: a member finds a file when
Microsoft Graph shows that this person can open it. Inherited permissions are part of the
answer. What cannot be read, or is unclear, closes the file. No file is ever open to everybody.

| Permission of the file at Microsoft | Who finds the file in Rudix |
|---|---|
| Person with read, write, or owner role | This person |
| Microsoft 365 or security group | Its members, those of nested groups included |
| Only the owners of a Microsoft 365 group | Nobody |
| Link for specific people | The people and groups it names |
| Link for the organization, or for anyone | Nobody by the link alone: it [works only for people who have it](https://learn.microsoft.com/en-us/sharepoint/shareable-links-anyone-specific-people-organization) |
| SharePoint site group, such as "Members" of a site | Nobody: Graph has [no way to list its members](https://learn.microsoft.com/en-us/graph/api/resources/sharepointgroup?view=graph-rest-1.0) |
| "Everyone" and "Everyone except external users" | Nobody |
| Permission with an end date, a link without download, an invitation nobody has accepted | Nobody |
| Other roles, apps | Nobody |
| Permissions that cannot be read | Only owners, admins, and the person who connected the source |

**Many team sites give access through site groups only.** Their files then stay closed to members in
Rudix. Give the library directly to the Microsoft 365 or security group, or decide in Rudix who may use
the content: set the connection to `record_only` or `open` and use
[collections and access rules](../22_AUTHORIZATION_SYSTEM.md). The access report of the connection
shows files without readers and groups that were never read.

People are matched by address only when the tenant has verified its domain and the person is not a guest,
since a guest's address is [not kept in step](https://learn.microsoft.com/en-us/entra/external-id/user-properties).
Everybody else, guests included, links their account once (Profile, Linked accounts). `User.ReadBasic.All`
does not show whether an account is blocked, so remove people who left from Rudix too.

### When permissions change

| Change at Microsoft | Reaches Rudix |
|---|---|
| Somebody joins or leaves a group | Next sync |
| Content or name of a file changes too | Next sync |
| Permissions of a library | Noticed by the next sync; the full pass after it updates all files |
| Permissions of a folder | The same. When more than ten folders of a library have permissions of their own, each is asked about in turn, over several syncs |
| Permissions of a single file only | Latest with the full pass every `CONNECTOR_SYNC_FULL_PASS_DAYS` days, or at once with a full sync |
| The signed-in account loses a library | The files leave with the full pass after the next sync |

Microsoft reports permission changes without a change of content
[only with `Sites.FullControl.All`](https://learn.microsoft.com/en-us/onedrive/developer/rest-api/concepts/scan-guidance).
When a file has a new text, its permissions are read again after the text, and only readers known to
both answers get it.

## Upgrade of existing connections

Nobody finds more or less after the update: a connection keeps its access policy, and those from
before are `record_only`, so roles, collections, and access rules decide as before. Settings with ids
stay valid and need no new setup. The first sync after the update reads nothing new; the one after it
is a full pass that stores the readers of all files. Unchanged files are not downloaded again.

To follow the permissions of Microsoft:

1. Add `User.Read`, `User.ReadBasic.All`, and `GroupMember.ReadBasic.All` to the app and grant admin
   consent. The old sign-in keeps working without them.
2. Sign in again on the connection, with an account that owns the sites.
3. Wait for a full pass, or start a full sync.
4. Open the access report. Look for files without known readers and for groups that were never read.
5. Switch the connection to `enforced` (`PUT /connectors/{id}/source-access`).

A connection that was set to `enforced` before the update was closed to everybody but owners, admins,
and the person who connected it. After the full pass it opens to the readers Microsoft shows.

## Sync and deletions

- Rudix keeps a change position for each library or folder. New, changed, renamed, moved, and deleted
  files arrive with the next sync.
- A changed selection, a library that is gone, or a change position that Microsoft no longer accepts
  starts a full pass.
- A library that refuses the account does not stop the others. Its files are then checked one by one and
  removed when they cannot be opened. When no chosen library can be read, the run fails with a
  message and removes nothing.

## Limits

- With `direct`, each file costs one more request. `none` makes the first sync of a large library
  faster.
- At most 500 folders with permissions of their own are remembered per library. Changes of others
  arrive with the regular full pass.
- Rate limits of Microsoft are waited for, then the sync goes on where it stopped.
- Files of a personal Microsoft account can be synced, but nobody can link such an account, so its
  files stay closed to other members under `enforced`.
- Microsoft offers no address that takes a token back. Disconnecting deletes the stored token in Rudix;
  to end the access at Microsoft too, remove the app under **Enterprise applications**.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). A real tenant must show:

- the consent page and which permissions the token really holds,
- that the login name next to a group ends with the group id. Microsoft does not document this form;
  a group without it stays closed,
- which permissions Graph lists for an account that is not the owner,
- whether a changed permission of a folder appears in the list of changes,
- that the site search with `*` lists all sites of the account,
- how Microsoft converts real files to PDF, and its real limits.

The [live check](./LIVE_CHECK.md) lists what is needed for a test with a real tenant.
