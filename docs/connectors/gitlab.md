# GitLab Connector

Read-only sync of chosen gitlab.com projects. Provider key: `gitlab`. Code:
`backend/app/domains/connectors/providers/gitlab/`. Contract:
[Building a Connector](../39_BUILDING_A_CONNECTOR.md).

## What is synced

| Content | Item type | Document |
|---|---|---|
| Markdown and text files of the default branch (`md`, `mdx`, `txt`, `rst`, `adoc`, and README, CHANGELOG, CONTRIBUTING without an ending) | `cloud_file` | The file |
| Issues, incidents, and tasks that GitLab lists as issues | `issue` | Title, state, author, description, comments |
| Merge requests | `issue` (`kind: merge_request` in the metadata) | The same; a remark on code names its file |
| Project wiki pages | `wiki_page` | Title and text |
| Source code | `cloud_file` | Only when switched on |

Left out: internal notes, notes GitLab writes itself, comments of access token bots, HTML comments,
symbolic links, submodules, Git LFS files, empty files, files above 2 MB, very long paths, and
folders such as `node_modules` and `vendor`. After 1,000 comments the document says that it was cut.
GitLab's file list has no sizes, so a file above 2 MB appears as an item without a document.

Epics, group wikis, comments on wiki pages, snippets, releases, images, attachments, and other
branches are not supported.

**Self-managed GitLab and GitLab Dedicated are not offered.** The shared sign-in posts the operator's
client secret to the token address without the outbound address check (`app/core/egress_guard.py`).
A host typed by a customer could receive that secret or point into the internal network. It needs
a checked sign-in and one client per host in the shared base first.

## Setup at GitLab

1. Open <https://gitlab.com/-/user_settings/applications>. For an application owned by a group:
   the group, Settings, Applications.
2. Redirect URI: the address Rudix shows for connectors. Keep "Confidential" on.
3. Choose the scope `read_api`, and `read_user` so that members can link their own account (see
   Access). No others.
4. Save, and store the application ID and secret in `CONNECTOR_OAUTH_CLIENTS` under the provider
   key `gitlab`.
5. Connect in Rudix and pick the projects from the list. It shows projects in which the signed-in
   person has at least the **Reporter** role.

Why `read_api`: issues, merge requests, members, and wikis have no smaller scope, and it covers
the files too, so `read_repository` is not asked for. The token reads everything the person may read;
Rudix reads only the chosen projects. It lasts two hours; refresh tokens work once.
Disconnecting revokes it.

Keep the Reporter role for that account. With less, GitLab hides confidential issues: one that
turns confidential would disappear from the list and keep its old readers in Rudix until the next full
pass.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `projects` | none | Picked from a list after signing in, by project ID, at most 500 |
| `include_files` | true | Documentation files |
| `include_issues` | true | |
| `include_merge_requests` | true | |
| `include_wiki` | true | |
| `include_source_code` | false | |
| `history_months` | 12 | Issues and merge requests updated in this period (1 to 120) |

All but the first are under "Advanced". After a change, the next sync only notes that everything has to
be read again, and the one after it is a full pass, which removes what is no longer selected.

## Changes

- **Issues:** by update time with keyset paging, with 10 minutes of overlap.
- **Merge requests:** by update time too. They have page numbers only, so each page starts at the
  last time seen.
- **Files:** a full pass reads the tree with keyset paging. A delta compares the folders of the last
  synced commit and the current one and opens only folders whose id differs. This finds edits, renames,
  and deletions, also after a force push. A lost commit or more than 2,000 waiting folders lead to
  a full pass.
- **Wiki:** GitLab lists pages without times, so the whole wiki is read in every sync and compared
  by content. Deleted pages are noticed at once in wikis of up to 500 pages, otherwise in the next full
  pass, also when at least 20 pages and at least half of them are missing at once. The time of a wiki page is the start of the project, because GitLab does not tell the real one.
- **Deleted or moved issues and merge requests** are in no list. The regular full pass
  (`CONNECTOR_SYNC_FULL_PASS_DAYS`) or a manual re-sync removes them.

## Access

GitLab sets the visibility of each kind of content apart, and so does Rudix.

| Content | Access |
|---|---|
| Project is public and this kind is open to everyone | `public()` |
| Issues and wiki otherwise | Members from the Guest role up |
| Files and merge requests otherwise | Members from the Reporter role up |
| Confidential issue, always | Members from the Planner role up |
| Member list not readable, and not public | `unknown()`, which is closed |

- Members come from `members/all`: direct, inherited from parent groups, and from invited groups. Only
  active ones count. They are read again after every sync.
- Internal notes never enter a document, also not one of a confidential issue. A note counts as
  internal unless GitLab says that it is not.
- Narrower than GitLab on purpose: Guests do not see confidential issues they wrote or are assigned
  to, Planners and custom roles do not see files and merge requests, and `internal` projects are open
  to members only. Merge requests are never more open than the code.
- Access is read again with each text. When an issue turns confidential, or a project closes, between
  the listing and the download, only readers whom both allow get the new text: usually nobody until
  the next sync. For files the project is asked at most once a minute, and comments are read a
  moment after their issue, so a change within that time still arrives with the next sync.
- "Public" means everybody on the internet at GitLab.com, so there are no guests to leave out.
- When a project changes its visibility, the next delta sends all its items again.
- No emails are used. The documentation does not say that a shown address is verified, so members
  link their own GitLab account (Profile, Linked accounts). That sign-in asks only for `read_user` and is given back at
  once. Bots, blocked, and locked accounts cannot be linked.

## Limits

On the Free plan 5,000 requests per hour and 100 per minute for a person, shared with that person's other
tools. A delta costs about six requests per project, plus two per changed folder; each changed issue or
merge request costs one more, and its download two to three. A 429 waits as long as GitLab says.

One project that cannot be read stops the sync of the connection, because a full pass that leaves
it out would remove its documents.

## Before offering it to customers

GitLab's [API terms](https://handbook.gitlab.com/handbook/legal/api-terms/), section 1.3.9, forbid
"bulk collection or scraping", including "repeated or systematic bulk exporting" of issue, merge
request, and code content, except where the law permits it. A separate agreement with GitLab can take
precedence. Have this checked before release.

## What the tests cannot prove

The tests use handwritten answers. Try with a real application before release:

- sign-in and refresh. GitLab's example of a refresh repeats `redirect_uri`; Rudix does not send it;
- that every edit or deletion of a comment changes the update time of its issue;
- the member list for projects with invited private groups and custom roles;
- how long the wiki list takes for a very large wiki (it must fit in 40 MB).

## Sources

Checked on 2026-12-27:
[OAuth](https://docs.gitlab.com/api/oauth2/),
[scopes](https://docs.gitlab.com/integration/oauth_provider/),
[paging](https://docs.gitlab.com/api/rest/),
[projects](https://docs.gitlab.com/api/projects/),
[repositories](https://docs.gitlab.com/api/repositories/),
[files](https://docs.gitlab.com/api/repository_files/),
[branches](https://docs.gitlab.com/api/branches/),
[issues](https://docs.gitlab.com/api/issues/),
[merge requests](https://docs.gitlab.com/api/merge_requests/),
[notes](https://docs.gitlab.com/api/notes/),
[wikis](https://docs.gitlab.com/api/wikis/),
[members](https://docs.gitlab.com/api/project_members/),
[roles](https://docs.gitlab.com/user/permissions/),
[confidential issues](https://docs.gitlab.com/user/project/issues/confidential_issues/),
[rate limits](https://docs.gitlab.com/user/gitlab_com/rate_limits/).
