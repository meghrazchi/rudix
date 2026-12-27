# Asana Connector

Read-only sync of chosen Asana projects. Provider key: `asana`. Code:
`backend/app/domains/connectors/providers/asana/`. Contract:
[Building a Connector](../39_BUILDING_A_CONNECTOR.md).

## What is synced

| Content | Item type | Document |
|---|---|---|
| Project | `record` | Name, owner, dates, description, and the latest status update |
| Task, milestone, approval | `issue` | Name, status, assignee, dates, custom fields, description, comments |
| File uploaded to a task, or to the key resources of a project (`pdf`, `docx`, `txt`, `md`, `csv`, up to 25 MB) | `attachment` | The file |

Not synced:

- **Project briefs, and status updates older than the latest one.** See "Why not everything".
- **Subtasks**, unless they are in a chosen project themselves. Asana does not mark a task as changed
  when its subtask changes, so a delta would miss them.
- Tasks in no chosen project, so also private tasks, and "My tasks".
- Custom fields that Asana marks as private, or whose setting is missing: they have readers of
  their own. The names of a task's projects: a reader of one project may not know the other.
- Files linked from Google Drive, Dropbox, OneDrive, or Box, and images.
- Activity such as "assigned to". After 1,000 comments only the latest are kept, and the document
  says so.

## Setup at Asana

1. Open <https://app.asana.com/0/my-apps> and create an app.
2. OAuth: add the callback address that Rudix shows for connectors.
3. OAuth, Permission scopes: leave "Full permissions" **off** and choose exactly the scopes below.
   Asana refuses the sign-in (`forbidden_scopes`) when they differ.
4. Manage distribution: allow the workspaces that will connect. New apps are private.
5. Store the client ID and secret in `CONNECTOR_OAUTH_CLIENTS` under the provider key `asana`.
6. Connect in Rudix and pick the projects. The person who signs in must be able to open all of
   them.

| Scope | Why |
|---|---|
| `projects:read` | Projects, their members, latest status |
| `tasks:read`, `custom_fields:read` | Tasks and the values of their fields |
| `stories:read` | Comments |
| `attachments:read` | Files |
| `users:read` | Addresses of members and of the people of the organization, to match them with people in Rudix |
| `teams:read`, `team_memberships:read` | People of a team that a project is open to |
| `workspaces:read` | The list of projects to choose from, and the email domains of the organization |

Access tokens last an hour and are refreshed. Disconnecting gives the refresh token back, which
ends the access tokens too.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `projects` | none | Picked from a list after signing in, at most 500, all of **one workspace** |
| `include_attachments` | true | Advanced: read uploaded files |

Projects of a second workspace are refused with a message: connect them separately. So every
connection stands for one organization at Asana and its people.

After a change, the next sync notes that everything has to be read again, and the one after it is a
full pass, which removes what is no longer selected.

## Changes

- **Tasks:** `modified_since` the last sync, with 10 minutes of overlap. A new comment counts.
- **Projects** and their files are read in every sync.
- **Only a full pass** (`CONNECTOR_SYNC_FULL_PASS_DAYS`, or a manual re-sync) finds deleted tasks,
  tasks taken out of every chosen project, and removed files. Asana's change feed (`/events`) has no
  read-only scope.
- **A deleted project** leads to a full pass, which removes its documents. A project the signed-in
  person may not open any more stops the sync with a message.
- Asana's places in a list run out after some minutes. The connector then starts that project's
  list again, at most three times in a run.

## Access

| Project | Readers |
|---|---|
| `public_to_workspace` | The project as a group: its members, and the people of the organization without its guests |
| `private` | The project as a group: its members |
| `private_to_team` (deprecated by Asana) | The same, plus the team without people who have limited access |
| Missing or unknown setting | `unknown()`, which is closed |

- A task or its file is open to the readers of **all chosen projects it is in**, together, as in
  Asana.
- A task whose list of projects is missing, or names no chosen project, is `unknown()`.
- People who see a task in Asana only as its assignee or follower, or through a project that was not
  chosen, do not see it in Rudix.
- **Teams added as members of a private project are not seen**, so their people get no access in
  Rudix unless they are members themselves. See the next section.
- **Guests.** Asana calls everybody a guest whose address is not in a domain of the organization,
  and shows them only what was shared with them. Its own mark (`is_guest`) needs "Full permissions",
  so the connector compares the addresses with `email_domains` of the organization. A guest reads a
  public project only as its member. In a workspace that is no organization, without domains, or
  when Asana does not show the people, only the members of a public project read it.
- People are read again after every sync. A project that turns private closes its group then.
- When a text is read again after the listing, the readers are read with it. A task that left a
  project in between does not reach the readers of that project.

## Why not everything

Asana has no read-only scope for `/memberships`, `/project_briefs`, `/status_updates`, and `/events`.
They need an app with "Full permissions", whose token can also change and delete data. Rudix
connectors are read-only, so these are not used. When Asana adds scopes, teams as members, briefs,
and all status updates can be added.

## Limits

150 requests a minute in free workspaces, 1,500 in paid ones, 50 at a time, and a quota on the cost of
answers. The connector asks one request after the other, only for the fields it uses, and waits as
long as `Retry-After` says. Each task costs two requests (comments, files), so a free workspace gets
through about 4,000 tasks an hour, plus downloads.

## What the tests cannot prove

The tests use handwritten answers. Try with a real app before release:

- sign-in with exactly these scopes, and that `current_status` and `members.email` come with them;
- that a task added to a project, moved, or with an edited comment is in `modified_since`. The
  documentation contradicts itself about moves: the parameter counts them, `modified_at` does not;
- that `/users` with a workspace lists everybody of the organization, and that `email_domains` has
  every approved domain. A missing one closes public projects to its people;
- the hosts of files. Allowed are Amazon S3 and `asanausercontent.com`; Asana documents only an S3
  example. Another host gives "no usable address for a file" and the file is left out;
- that an expired place is answered with status 400, as people report in Asana's forum.

**Before offering this to customers**, have the
[Developer Terms](https://asana.com/terms/developer-terms) checked. Excerpts found by search forbid
using content from the API to train, fine-tune, benchmark, or evaluate AI models without Asana's
consent. Rudix has evaluation features that could use such documents. The full text could not be read
when this was written.

## Sources

Checked on 2026-12-27: [API description](https://github.com/Asana/openapi/blob/master/defs/asana_oas.yaml),
[OAuth](https://developers.asana.com/docs/oauth),
[scopes](https://developers.asana.com/docs/oauth-scopes),
[scopes, announcement](https://forum.asana.com/t/new-oauth-permission-scopes/1048556),
[endpoints without a scope](https://forum.asana.com/t/feature-request-read-only-oauth-scope-for-enhanced-security/1045862),
[paging](https://developers.asana.com/docs/pagination),
[expired places](https://forum.asana.com/t/exception-your-pagination-token-has-expired/145819),
[rate limits](https://developers.asana.com/docs/rate-limits),
[errors](https://developers.asana.com/docs/errors),
[project privacy](https://forum.asana.com/t/change-upcoming-changes-to-project-privacy-settings/487164),
[teams as members](https://forum.asana.com/t/change-project-team-sharing-is-coming/740939),
[guests](https://help.asana.com/s/article/guest-basics),
[private custom fields](https://forum.asana.com/t/new-private-custom-fields/1031573).
