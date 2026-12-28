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
| `GroupMember.ReadBasic.All` | Optional, **admin consent** | The [members of a group](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0) |
| `offline_access` | Recommended | Refresh token |
| `AllSites.Read`, under **SharePoint** and not under Microsoft Graph | Optional, **grant admin consent** | The members of the groups that belong to a site, see [Site groups](#site-groups) |

Rudix asks for no permission to write. It does not ask for `Sites.FullControl.All`, which Microsoft
requires to list the permissions of a site itself.

A normal sign-in does not ask for `GroupMember.ReadBasic.All`, so it needs no administrator. Files
shared only with a group then stay closed, and the permission review of the connection says so. To read
groups, an administrator grants the permission for the app, and the person who connects ticks "Also read
the members of Microsoft 365 and security groups". An existing connection signs in again through
`POST /connectors/oauth/connect` with its `connection_id` and all wanted permissions in
`requested_scopes`.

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
| Microsoft 365 or security group | Its members, those of nested groups included, when `GroupMember.ReadBasic.All` is allowed. Otherwise nobody |
| Only the owners of a Microsoft 365 group | Nobody |
| Link for specific people | The people and groups it names |
| Link for the organization, or for anyone | Nobody by the link alone: it [works only for people who have it](https://learn.microsoft.com/en-us/sharepoint/shareable-links-anyone-specific-people-organization) |
| SharePoint site group, such as "Members" of a site | Its members, when `AllSites.Read` is allowed: people by their Entra id, and the members of whole Microsoft 365 and security groups inside it. Otherwise nobody |
| "Everyone" and "Everyone except external users" | Nobody |
| Permission with an end date, a link without download, an invitation nobody has accepted | Nobody |
| Other roles, apps | Nobody |
| Permissions that cannot be read | Only owners, admins, and the person who connected the source |

### Site groups

Many team sites give access only through their own groups: Owners, Members, and Visitors. The setup page
says before the first sync that such files stay closed until this is prepared:

1. In the app registration, open **API permissions**, **Add a permission**, **SharePoint**, **Delegated
   permissions**, and add `AllSites.Read`. Choose **Grant admin consent**.
2. The Members group of a team site usually contains the Microsoft 365 group of the team, so allow
   `GroupMember.ReadBasic.All` too, and connect with the box for members of groups.
3. Sign in with an account that may see the members of the site groups. A group can be set so that
   [only its members see who is in it](https://learn.microsoft.com/en-us/previous-versions/office/developer/sharepoint-rest-reference/dn531432(v=office.15)).

Nothing has to be changed in Rudix, and nobody signs in again for step 1: the next sync tries again.

How it works: Graph names a site group by a number that is
[unique only within the site](https://learn.microsoft.com/en-us/graph/api/resources/sharepointidentityset?view=graph-rest-1.0),
and its resource for SharePoint groups covers
[only containers of SharePoint Embedded](https://learn.microsoft.com/en-us/graph/api/resources/sharepointgroup?view=graph-rest-1.0).
SharePoint's own REST service lists the members:
[`/_api/web/sitegroups(<id>)/users`](https://learn.microsoft.com/en-us/previous-versions/office/developer/sharepoint-rest-reference/dn531432(v=office.15)).
Rudix gets a token for it with the stored refresh token, which is
[not tied to one resource](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens).
The token is not stored, and it goes only to the SharePoint host that Graph names for the tenant, or to
the OneDrive host that belongs to it. `AllSites.Read` is named by the
[CLI for Microsoft 365](https://pnp.github.io/cli-microsoft365/cmd/spo/group/group-member-list/);
we found no page of Microsoft that states the permission for each address.

- People count by their Entra id. SharePoint
  [keeps the sign-in name of a deleted account](https://learn.microsoft.com/en-us/troubleshoot/sharepoint/sharing-and-permissions/fix-site-user-id-mismatch),
  so a name alone opens nothing.
- Membership is never guessed from the name of a group or from the team a site belongs to.
- "Everyone", owners-only entries, and people without an Entra id open nothing.

Without `AllSites.Read`, share the library directly with people or, with the box for groups, with the
Microsoft 365 or security group. Or decide in Rudix who may use the content: set the connection to
`record_only` or `open` and use [collections and access rules](../22_AUTHORIZATION_SYSTEM.md). The
access report shows files without readers and groups that were never read.

### People

People are matched by address only when the tenant has verified its domain and the person is not a guest,
since a guest's address is [not kept in step](https://learn.microsoft.com/en-us/entra/external-id/user-properties).
Everybody else, guests included, links their account once (Profile, Linked accounts). `User.ReadBasic.All`
does not show whether an account is blocked, so remove people who left from Rudix too.
An account that Microsoft no longer knows, or whose address is no longer verified, loses the stored
address with the next check of one of its files or groups, although SharePoint still lists it.

### When permissions change

| Change at Microsoft | Reaches Rudix |
|---|---|
| Somebody joins or leaves a group, a site group included | Next sync |
| Content or name of a file changes too | Next sync |
| Permissions of a library | Noticed by the next sync; the full pass after it updates all files |
| Permissions of a folder | The same. When more than ten folders of a library have permissions of their own, each is asked about in turn, over several syncs |
| Permissions of a single file only | When its turn comes, see below; at the latest with the full pass every `CONNECTOR_SYNC_FULL_PASS_DAYS` days, or at once with a full sync |
| The signed-in account loses a library | The files leave with the full pass after the next sync |

Microsoft reports permission changes without a change of content
[only with `Sites.FullControl.All`](https://learn.microsoft.com/en-us/onedrive/developer/rest-api/concepts/scan-guidance),
which would let the app change every site. Rudix does not ask for it. Instead each sync reads the
permissions of `CONNECTOR_ACCESS_CHECKS_PER_RUN` (200) stored files again, those unchecked for the
longest time first. A lost right on a single file ends after at most (files / 200, rounded up) syncs:

| Files in the connection | With a sync every hour | With 1,000 files in each sync |
|---|---|---|
| 200 | 1 hour | 1 hour |
| 1,000 | 5 hours | 1 hour |
| 10,000 | 50 hours | 10 hours |
| 33,600 or more | 7 days, the full pass | 34 hours and more |

This holds while Microsoft answers; a sync that is told to wait checks fewer files. A sync that
fails for another reason, for example without a choice of sites, still checks. When the sign-in of the
connection is no longer valid, nothing can be checked: people named on a file keep it until somebody
signs in again or disconnects the source, and members of groups keep it for at most
`CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS` (7 days). The same time counts for a group whose members
Microsoft refuses to show from now on. 200 files are ten
[batches](https://learn.microsoft.com/en-us/graph/json-batching) and about 1,000 resource units, below
the [1,250 a minute](https://learn.microsoft.com/en-us/sharepoint/dev/general-development/how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online)
of the smallest tenant. `0` turns the checks off.

When a file has a new text, its permissions are read again after the text, and only readers known to
both answers get it.

## Upgrade of existing connections

Nobody finds more or less after the update: a connection keeps its access policy, and those from
before are `record_only`, so roles, collections, and access rules decide as before. Settings with ids
stay valid and need no new setup. The first sync after the update reads nothing new; the one after it
is a full pass that stores the readers of all files. Unchanged files are not downloaded again.

To follow the permissions of Microsoft:

1. Add `User.Read` and `User.ReadBasic.All` to the app, and for groups `GroupMember.ReadBasic.All` and
   `AllSites.Read` with admin consent. The old sign-in keeps working without them.
2. Sign in again on the connection, with an account that owns the sites. For groups, name
   `GroupMember.ReadBasic.All` as described under the permissions.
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

- Some rules of SharePoint stand beside the permissions of a file, and Graph does not list them there.
  Rudix does not know them, so a person with a permission finds the file although SharePoint would not
  open it. Leave such sites and libraries out:
  - [restricted access control](https://learn.microsoft.com/en-us/sharepoint/restricted-access-control),
    which lets only members of certain groups into a site,
  - libraries with
    [drafts or content approval](https://support.microsoft.com/en-US/SharePoint/lists/documents-and-library/how-versioning-works-in-lists-and-libraries):
    Rudix reads the version that the signed-in account sees, which can be a draft that readers do not
    see yet.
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
- that `AllSites.Read` is enough to list the members of a site group, that the number in the permission
  is the number of the group in the REST service, and that the answer has the Entra id of each person.
  When one of these is not so, the group opens nothing,
- whether a changed permission of a folder appears in the list of changes,
- that the site search with `*` lists all sites of the account,
- how Microsoft converts real files to PDF, and its real limits.

The [live check](./LIVE_CHECK.md) lists what is needed for a test with a real tenant.
