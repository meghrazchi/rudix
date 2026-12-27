# Wrike connector (`wrike`)

Read-only sync of chosen Wrike spaces, folders, and projects.

## What is synced

- Tasks and subtasks: title, status, importance, assignee names, dates, description, comments.
- Projects (folders with project data): title, status, owners, dates, description.
- Files uploaded to tasks and projects: PDF, DOCX, TXT, Markdown, CSV, up to 25 MB.

Not synced: project and folder comments, custom fields, files of plain folders, files kept
outside Wrike (Google Drive, OneDrive, and so on), previous file versions, the recycle bin.

## Setup

1. Create an API app in the [Wrike App Console](https://www.wrike.com/appconsole.htm?#/api) and
   add the Rudix redirect address.
2. Put the client id and secret into the operator settings, then connect in Rudix.
3. Choose spaces, folders, or projects.

Connect a person who can open everything that was chosen. One sign-in belongs to one Wrike
account. Wrike's collaborator license cannot use API apps.

| Setting | Default | Meaning |
|---|---|---|
| `locations` | required | Spaces, folders, projects; everything inside is read |
| `include_attachments` | on | Read uploaded files |
| `trust_inherited_sharing` | off | The account does not use Selective Sharing (see Access) |
| `open_public_spaces` | off | Public spaces are readable by all regular users |

## Scopes

`wsReadOnly` (accounts, contacts, spaces, folders, tasks, comments, files) and
`amReadOnlyGroup` (members and subgroups of user groups). Nothing can be written.

Wrike answers the sign-in with a `host`. Only `www.wrike.com`, `app-us2.wrike.com`, and
`app-eu.wrike.com` are accepted; the token goes nowhere else. A file redirect is followed without
the token, and only to `wrike.com` or Amazon S3. Wrike documents no address to revoke a token:
after disconnecting, remove the app in Wrike.

## Access

- People and user groups in the `sharedIds` of a task, folder, or project can read it. A group
  includes its subgroups. Deactivated, pending, and deleted contacts give nothing.
- Sharing that flows down from folders, projects, parent tasks, and spaces (including space
  members) is applied only when it is certain. "Selective Sharing" (Pinnacle, Apex, legacy
  Enterprise) stops that flow, and the API does not show where. So it is applied when the account
  plan is Free, Premium, Business, or CreativeBusiness, or when the admin turns on
  `trust_inherited_sharing`. Otherwise only direct sharing and direct space membership count.
  This closes items; it never opens them.
- A Public space is open to all regular users in Wrike, but not to external users,
  collaborators, contributors, or viewers. The API does not tell contributors and viewers apart,
  so this counts only with `open_public_spaces`. It never includes external users or
  collaborators, and it is never `public`.
- No proven reader means `unknown`, which is closed.
- An address opens documents only to the Rudix member it belongs to. Wrike's documentation does
  not say that addresses of active users are verified.

## Changes and deletions

A delta asks each chosen location for tasks by `updatedDate`, and the account for new comments
and files. If folders, their sharing, spaces, contacts, or settings changed, or the last run is
older than six days, a full pass runs. Group and space members are read at every run.

Only a full pass notices: deleted tasks, tasks moved out of the chosen locations, edited or
deleted comments, removed files, and a changed sharing list of a task that did not change its
`updatedDate`. Every item that a full pass does not list is read by id before it is removed.

## Limits

- 400 requests a minute per user; after a limit without a wait time the connector waits a minute.
- At most 100 chosen locations and 5,000 folders inside them.
- A task costs up to two extra calls (comments, files), so a first sync of a large account takes
  long.

## Terms

The [Wrike API terms](https://www.wrike.com/api-terms/) name no ban on storing, indexing, or AI
processing of a customer's content. They require attribution and working links to the source,
allow Wrike to limit use, require a distinct benefit from apps offered to others (1.4), and
forbid retrieving or indexing the service "for any unauthorized purpose" (1.8.7). Have them
checked before offering the connector to customers.

## Tests

`backend/tests/test_connector_wrike*.py` and the simulated service
`backend/tests/connector_simulation/providers/wrike.py`. No real account was used, so they cannot
show how a real Wrike account answers.

## Not verified

- The current reference schema does not list the full folder model (`sharedIds`, `parentIds`,
  `description`, `updatedDate`, `permalink`), or say whether `sharedIds` includes inherited
  people.
- Which `subscription.type` each current plan reports, and whether an account that moved down
  from a plan with Selective Sharing keeps it on old folders.
- Whether a comment or a change of sharing moves `updatedDate` of a task.
- Whether the file download redirects, and to which hosts.
- Whether `amReadOnlyGroup` needs an administrator. Without it group-shared items stay closed.
- The OAuth guide says to refresh at the account's own host, but its example uses
  `login.wrike.com`, which the connector uses.

## Sources

- [OAuth 2.0](https://developers.wrike.com/docs/oauth-20-authorization)
- [Errors and limits](https://developers.wrike.com/docs/errors-api-reference-v4)
- [Tasks](https://developers.wrike.com/reference/gettasksempty),
  [folder tasks](https://developers.wrike.com/reference/getfolderssingletasks),
  [folders](https://developers.wrike.com/reference/getfoldersempty),
  [spaces](https://developers.wrike.com/reference/getspacesempty),
  [groups](https://developers.wrike.com/reference/getgroupssingle),
  [contacts](https://developers.wrike.com/reference/getcontactsempty),
  [comments](https://developers.wrike.com/reference/getcommentsempty),
  [attachments](https://developers.wrike.com/reference/getattachmentsempty)
- [Sharing](https://help.wrike.com/hc/en-us/articles/209603849),
  [Selective Sharing](https://help.wrike.com/hc/en-us/articles/1500005219462),
  [space types](https://help.wrike.com/hc/en-us/articles/1500005120381),
  [user groups](https://help.wrike.com/hc/en-us/articles/209602989),
  [user types](https://help.wrike.com/hc/en-us/articles/4410034413079),
  [data centers](https://help.wrike.com/hc/en-us/articles/115004562769)
