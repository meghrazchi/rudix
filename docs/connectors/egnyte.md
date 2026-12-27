# Egnyte connector

Read-only. Indexes the files of shared folders an admin chooses. The connector sends GET requests
only; Egnyte has no read-only scopes.

## What is synced

- Chosen folders directly below `/Shared`, with all subfolders. The whole of `/Shared` cannot be
  chosen, because every folder costs a request.
- Files of type PDF, DOCX, and TXT (MD, CSV, and JSON when selected), up to the size limit. Older
  versions, comments, metadata, and links are not synced.
- Folders are stored as items without text.
- Private folders (`/Private`) are never listed and no file in them is read, also when a chosen
  folder or a file was moved there. The change list of Egnyte covers the whole domain, so it names
  changes in private folders too; Rudix drops those entries at once and stores and logs nothing of
  them.

## Setup at Egnyte

1. An Egnyte domain admin creates an API key of the type "Public Application", either in the Egnyte
   admin console (Apps & Integrations, Create API Key) or at
   [developers.egnyte.com/my-apps](https://developers.egnyte.com/my-apps). Set the redirect URI of
   this installation. Trial, Team, and Legacy Office plans get no keys. A key used for several
   customers has to be approved by Egnyte; until then it works only with one test domain.
2. Add the key and secret to `CONNECTOR_OAUTH_CLIENTS` with provider key `egnyte`.
3. Connect: enter the domain (`acme` for `acme.egnyte.com`), sign in **as an Egnyte
   administrator**, and pick the folders. Other accounts are refused when the folders are listed,
   because they cannot read users. A dedicated administrator account is best: Egnyte ends the
   access when that person changes the password.

| Setting | Default | |
|---|---|---|
| `domain` | | One host label. Rudix talks to `<domain>.egnyte.com` only and follows no redirect |
| `folders` | | Folder ids, chosen from a list; they stay valid when a folder is renamed |
| `file_types` | pdf, docx, txt | Advanced |
| `max_file_size_mb` | 25 | Advanced, at most 100 |

## Scopes and why

| Scope | Why |
|---|---|
| `Egnyte.filesystem` | List folders, download files, read events |
| `Egnyte.permission` | Read the permissions of folders |
| `Egnyte.user` | User ids, addresses, types, and whether an account is active |
| `Egnyte.group` | Names, ids, and members of groups |

Egnyte grants scopes per API and not per operation, so all of them would also allow writing.

## Access rules

- Permissions belong to folders. The listing of a folder reports what holds on it, inherited
  entries included, and every file gets the readers of its folder.
- `Viewer Only`, `Viewer`, `Editor`, `Full`, and `Owner` read. `Nav`, `None`, and levels Rudix does
  not know do not. `Viewer Only` people can preview but not download in Egnyte; in Rudix they can
  use the text like other readers.
- A person's own entry wins over groups. Somebody with `None` is left out of every group of that
  folder. Egnyte says that a group can win over a `None` set through its API; Rudix then shows
  that person less than Egnyte does, never more.
- Custom groups are sent by id. All Administrators, All Power Users, All Standard Users, and All
  Standard Users and Power Users are built from the user type, because Egnyte does not list them.
- Nothing is public, not even a folder all users can read.
- Disabled users and service accounts read nothing. A name Rudix cannot find opens nothing.
- **Unknown (closed)**: the files of a folder whose permissions Egnyte refuses, leaves out, or sends
  empty; of a folder where somebody unknown is shut out while a group may read; and of one where
  so many people are shut out that the list does not fit.
- Addresses are the ones of the Egnyte account; an address that waits for confirmation is not used.
  Egnyte's documentation does not say that every other address is verified. Domain admins control
  them, and an address opens documents only to the Rudix member it belongs to.
- When a file has another text at the download than in the listing (compared by SHA-512), its
  readers are read again, and only people allowed both times get it.
- Links to files (also "anyone with the link") do not count as access.

## Changes

- A full pass notes the position in the event list and then lists every folder. The cursor holds the
  walk, so a restart goes on where it stopped. When a folder changes while it is read, it is read
  again from its start.
- After that only events are read. A new, edited, or renamed file lists its folder again; a deleted
  file or one moved away is removed without another request. A moved, renamed, copied, or restored
  folder and changed permissions list that folder **and everything below it**, so new readers
  reach all files. A change above a chosen folder lists the chosen folder.
- The next run is a full pass when events do not tell everything: a deleted folder or one moved
  away (Egnyte names only the folder, not its files), a position Egnyte no longer has (it keeps
  30 days and at most 500,000 events), changed settings, 20 or more deletions that are at least
  half of the source, or more changes than a full pass would cost (at most 50,000 events). Such changes arrive one sync
  interval later.
- When Egnyte has none of the chosen folders any more, the run fails and says so, and nothing is
  removed. Choose other folders, or disconnect to remove the documents.
- Group members and users are read at the end of a run, at most every six minutes per request
  that reading them took: about 20 minutes for a small company, five hours for 5,000 users. Leaving a
  group reaches Rudix after that time.

## Limits and what a large folder costs

Egnyte allows 2 requests per second and, by plan, 1,000 to 4,000 per day. Rudix waits as long as Egnyte
asks and goes on from the same place; a used-up day ends at 00:00 UTC.

| What | Requests |
|---|---|
| A sync without changes | 1, plus users and groups when they are due |
| Users and groups | 1 per 100 users, 1 per 100 groups, 1 per group that is used; at most about 240 a day per worker process |
| A full pass | 1 per folder, and 1 more for every further 199 entries of a large folder |
| First sync | A full pass, and 1 per file |
| Changed permissions or a move | 1 per folder below |
| A file that changed between listing and download | 2 more |

So 200 folders with 5,000 files take about 5,200 requests: six days with 1,000 requests a day, two
days with 4,000. A single folder with 5,000 files takes 26 requests to list and 5,000 to download.
Later syncs of the same source take 1 request plus the changes, and a full pass (every
`CONNECTOR_SYNC_FULL_PASS_DAYS` days) 200. Choose small folders first, sync hourly or less often
(Egnyte asks for at least 5 minutes between reads of events), and ask Egnyte for a higher limit
before a large rollout. A run that waits more than `CONNECTOR_SYNC_MAX_DEFERRALS` times without
progress fails and is started again by the schedule.

At most 50 chosen folders, and 10,000 folders waiting to be listed at one time.

## Not verified

No Egnyte account was used. These points are in no official page that could be read, or the pages
disagree:

- That the `permissions` of a folder listing include inherited entries. The page speaks of permissions
  "applicable to this folder"; another vendor's public connector reports it from live tests. If
  they did not, people with inherited access would see less, never more.
- Which scope reading `permissions` with a listing needs. `Egnyte.permission` is asked for to be safe.
- Whether permissions can also be set on single files. The Permissions API knows folders only.
- The largest `count` of a listing (200 is used), and whether ids stay the same after a move. A
  different id in the event is handled.
- The answer at the limit: the pages name 429, 409, and 403 with `X-Mashery-Error-Code`. All three are
  understood.
- Whether events cover every way permissions change, such as switching inheritance off. A weekly
  full pass corrects what they miss.
- The addresses `/navigate/file/<id>` and `/navigate/folder/<id>` used for links to Egnyte.
- Whether giving the token back works without the token in the header, which Egnyte's example has.

Egnyte's [API terms](https://developers.egnyte.com/integration/terms) do not name storing, indexing, or
AI use. They forbid applications that compete with Egnyte (1.7), and Egnyte sells its own AI search.
Have this cleared with Egnyte before offering the connector to customers.

## Sources

Checked on 2026-12-27.

- [Authentication and scopes](https://developers.egnyte.com/integration/cfs/api-docs/authentication),
  [getting started and limits per plan](https://developers.egnyte.com/integration/cfs/api-docs/getting-started)
- [File system](https://developers.egnyte.com/integration/cfs/api-docs/file-system-management),
  [events](https://developers.egnyte.com/integration/cfs/api-docs/events-api),
  [permissions](https://developers.egnyte.com/integration/cfs/api-docs/permissions-api)
- [Users](https://developers.egnyte.com/integration/cfs/api-docs/user-management-api),
  [groups](https://developers.egnyte.com/integration/cfs/api-docs/group-management)
- [Best practices](https://developers.egnyte.com/integration/cfs/api-docs/best-practices),
  [throttling](https://egnyte.github.io/integrations-cookbook/throttling.html)
- [Permissions FAQ](https://helpdesk.egnyte.com/hc/en-us/articles/229513087-Permissions-FAQs) (read
  through search results only; the page refuses automated reading)
- [Another vendor's connector](https://github.com/onyx-dot-app/onyx/pull/17602), for behavior seen live
