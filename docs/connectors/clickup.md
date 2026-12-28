# ClickUp connector

Read-only. An administrator signs in, chooses Spaces of one Workspace, and syncs.

## What is synced

| Content | Notes |
|---|---|
| Tasks and subtasks of the chosen Spaces | Name, status, assignees, tags, dates, description, comments with replies. Closed tasks too |
| Files uploaded to tasks | pdf, docx, txt, md, csv up to 25 MB. Setting `include_attachments` (on) |
| Docs pages | Setting `include_docs` (off). Docs that hang on a chosen Space, or on a Folder or List in it |

Not synced: archived tasks, Spaces, Folders, Lists and Docs; custom fields; the names of Spaces,
Folders and Lists (a reader of one task may not see them); Docs of a task or of the whole
Workspace; chat, whiteboards, dashboards.

## Setup

1. A Workspace owner or admin creates an app in ClickUp (avatar, Settings, Apps, Create new app)
   and adds the redirect URL of Rudix. See
   [Authentication](https://developer.clickup.com/docs/authentication).
2. The operator stores the client id and secret for the provider `clickup` in
   `CONNECTOR_OAUTH_CLIENTS`.
3. An administrator connects, allows the Workspace in ClickUp, and chooses Spaces (at most 40,
   all from one Workspace). Spaces of two Workspaces can be saved, but the sync refuses them
   before it calls ClickUp.

ClickUp has **no scopes**: the token can do whatever the signed-in person can do, including
writing. The connector sends only `GET` requests. Tokens do not expire and there is no documented
endpoint to revoke one; after a disconnect, remove the app in ClickUp.

Sign in with a person who can open everything that should be found. What that person cannot open
is not synced.

## Who can find what

The connector asks ClickUp for the
[effective privacy](https://developer.clickup.com/reference/publicgeteffectiveacl) of every task
and the [people with an entry](https://developer.clickup.com/reference/publicgeteffectiveaclentries)
on it or above it.

| Case | Readers in Rudix |
|---|---|
| Task not private | The full members of the Workspace, and everybody with an entry |
| Task private | Only the people with an entry |
| ClickUp does not tell, or refuses | Unknown, which is closed |
| Files | As their task |
| Docs pages | Unknown: the public API does not say who may open a Doc |

A full member is an owner, admin, or member with a built-in role. Guests, limited members, people
with a custom role, and people whose role ClickUp does not report find only what has an entry for
them. An address is used only for a person who has accepted the invitation. ClickUp names an
address for each of them, so linking an own account is not offered; its tokens do not end and cannot
be given back.

A task is never "public": guests would count as everybody.

## Changes

- A sync reads tasks whose `date_updated` is newer than the last run, and Docs pages edited since.
- **Deletions, moves out of the chosen Spaces, and changes of sharing or privacy arrive with the
  next full pass.** ClickUp's lists do not name them. A sync asks for a full pass when the last
  one is older than the interval below, and the run after it reads everything:

  | Tasks seen by the last full pass | Full pass at least every |
  |---|---|
  | up to 9,000 | 24 hours |
  | up to 27,000 | 72 hours |
  | more | 7 days |

  The intervals assume the lowest limit (about 1,500 tasks an hour), where reading everything
  then takes at most a quarter of the interval up to 27,000 tasks; above about 250,000 tasks a
  full pass takes longer than the 7 days. Until the full pass ends, the old access stays, so the
  delay is the interval plus the time between syncs plus the pass itself. Start a full sync to
  apply a change at once. `CONNECTOR_SYNC_FULL_PASS_DAYS` can make full passes more frequent.
  Membership of the Workspace is read at every run.
- Before an item is removed after a full pass it is read by id.
- Tasks that are deleted while a list is read do not hide others: each step goes on behind the tasks read
  last. When all of those are gone, a full pass follows.
- A task whose comments ClickUp refuses is synced without them, and its text says so. An item whose
  answer cannot be used is never taken for a deleted one.

## Limits

- ClickUp allows [100 calls a minute per token](https://developer.clickup.com/docs/rate-limits)
  on Free Forever, Unlimited and Business, 1,000 on Business Plus, and 10,000 on Enterprise.
  A task costs about four calls, so the lower plans read about 25 tasks a minute.
- Per task at most 200 comments and 25 reply threads.
- Files are fetched from `*.clickup-attachments.com` without the token. A Workspace that requires
  a login for attachments gets the task, but no file content.

## API terms

ClickUp's [Developer Terms](https://clickup.com/terms/developer-terms) (section 6) allow
processing end user data only as agreed, forbid using it to train AI or machine learning models,
and require deleting it within 10 days after the app is deauthorized or the person withdraws
consent (and telling marketplace@clickup.com), unless the person agrees in writing to longer
retention. Disconnecting in Rudix must therefore go together with removing the synced data.
Legal review is needed before the connector is offered to customers.

## What the tests cannot prove

Nothing was run against ClickUp. To check with a real Workspace:

- that an OAuth app may call the v3 privacy endpoints and the v3 Docs endpoints;
- that the effective entries list people who have access through a user group, and how they treat
  a private place inside a shared one;
- that `/v2/team` returns `role`, `role_subtype`, `custom_role` and `date_joined` for members
  (without the role nobody gets access through membership, without the date no address is used),
  and how a limited member is reported;
- that a new comment or file changes `date_updated`;
- how ClickUp answers for a deleted task, and whether the team task list sends `last_page`;
- that the token request accepts the standard form fields Rudix sends.

## Sources

[Authentication](https://developer.clickup.com/docs/authentication),
[access token](https://developer.clickup.com/reference/getaccesstoken),
[rate limits](https://developer.clickup.com/docs/rate-limits),
[errors](https://developer.clickup.com/docs/common_errors),
[workspaces](https://developer.clickup.com/reference/getauthorizedteams),
[spaces](https://developer.clickup.com/reference/getspaces),
[team tasks](https://developer.clickup.com/reference/getfilteredteamtasks),
[task](https://developer.clickup.com/reference/gettask),
[comments](https://developer.clickup.com/reference/gettaskcomments),
[replies](https://developer.clickup.com/reference/getthreadedcomments),
[folders](https://developer.clickup.com/reference/getfolders),
[search Docs](https://developer.clickup.com/reference/searchdocspublic),
[Doc pages](https://developer.clickup.com/reference/getdocpagespublic).
