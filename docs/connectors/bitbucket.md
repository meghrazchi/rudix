# Bitbucket Connector

Read-only sync of chosen Bitbucket Cloud repositories. Provider key: `bitbucket`. Code:
`backend/app/domains/connectors/providers/bitbucket/`. Contract:
[Building a Connector](../39_BUILDING_A_CONNECTOR.md).

## What is synced

| Content | Item type | Document |
|---|---|---|
| Markdown and text files of the main branch (`md`, `mdx`, `txt`, `rst`, `adoc`, and README, CHANGELOG, CONTRIBUTING without an ending) | `cloud_file` | The file |
| Pull requests in every state | `issue` (`kind: pull_request` in the metadata) | Title, state, author, description, comments; a remark on code names its file |
| Source code | `cloud_file` | Only when switched on |

**Issues and wikis are not synced because they no longer exist.** Atlassian removed both from
Bitbucket Cloud, from the pages and from the API (last update of the announcement: 20 August 2026).
Teams that moved their issues to Jira use the Jira connector.

Left out: comment drafts, deleted comments, comments of apps, symbolic links, submodules, Git LFS files,
empty and binary files, files that are not UTF-8, files above 2 MB, very long paths, and folders
such as `node_modules` and `vendor`. After 1,000 comments the document says that it was cut. Pull
request tasks, approvals, diffs, commits, snippets, downloads, pipelines, attachments, and other
branches are not supported. Neither is Bitbucket Data Center: its API is a different one, on the
customer's own host.

## Setup at Bitbucket

1. Open <https://bitbucket.org/account/workspaces/>, choose the workspace, then Settings, Workspace
   settings, OAuth consumers, Add consumer.
2. Callback URL: the address Rudix shows for connectors.
3. Permissions, exactly these: Account **Read** (`account`), Repositories **Read** (`repository`), Pull
   requests **Read** (`pullrequest`). Bitbucket gives the token whatever the consumer has, so Rudix
   refuses the sign-in when the consumer has a write permission or lacks one of the three.
4. Save, and store the key and secret in `CONNECTOR_OAUTH_CLIENTS` under the provider key `bitbucket`.
5. Connect in Rudix **with an account that administers the repositories**, and pick them from the list.
   All of them must be in one workspace; connect another workspace separately.

Why these scopes: `account` lists the workspaces to choose from, `repository` reads files and the
readers of a repository, `pullrequest` reads pull requests and comments. The token reads everything
the person may read; Rudix reads only the chosen repositories.

The token lasts one to two hours (Bitbucket's pages differ; Rudix uses the time in the answer). Each
refresh gives a new refresh token, and one that is not used for three months ends: the connection has to
be signed in again.

**Disconnecting deletes the tokens in Rudix only.** Bitbucket documents no address to give a token back.
Remove the access in the person's Bitbucket settings under App authorizations, or delete the consumer.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `repositories` | none | Picked from a list after signing in, at most 500, one workspace. Stored as `<workspace id>/<repository id>`, so a rename changes nothing |
| `include_files` | true | Documentation files |
| `include_pull_requests` | true | |
| `include_source_code` | false | |
| `history_months` | 12 | Pull requests updated in this period (1 to 120) |

All but the first are under "Advanced". After a change, the next sync only notes that everything has to
be read again, and the one after it is a full pass, which removes what is no longer selected.

## Changes

- **Files, full pass:** the folders of one commit, ten levels in one list. When Bitbucket answers 555
  (too much work), fewer levels are asked for. Bitbucket gives no id of a file's content, so every
  wanted file is read once in every full pass to see whether it changed.
- **Files, delta:** the comparison of the last synced commit and the current one names the paths, and
  each is looked up in the current commit. This finds edits, renames, and deletions, also after
  a force push. A missing file counts as deleted only while the commit itself can be read. A lost commit
  or a comparison that is too large leads to a full pass.
- **Pull requests:** in the order of their last update, with 10 minutes of overlap. Each page starts at the
  last time seen, so one that changes meanwhile is not missed. Bitbucket cannot delete them.
- When a repository changes its visibility, or its readers become readable, the next delta sends all of its
  items again.

## Access

| Repository | Access |
|---|---|
| Public (`is_private` is false) | `public()`: everybody on the internet can read it and its pull requests |
| Private, signed-in person is its administrator | People with an effective permission on it |
| Private, readers not shown to the signed-in person | `unknown()`, which is closed |

- The readers come from `/workspaces/{workspace}/permissions/repositories/{repository}`: the highest
  permission of each person, whether given directly, through a group, the project, or the workspace.
  Only administrators of the repository may ask. They are read again after every sync. Apps and
  closed accounts are left out.
- The older addresses across workspaces (`/user/permissions/...`, `/workspaces`, `/repositories` without a
  workspace) were removed in 2026 and are not used.
- A listed text keeps the readers of the moment it was read. A text read later is stored with the readers
  Bitbucket shows then: when a repository was closed in between, the wider access is not used. For
  files the repository is asked at most once a minute.
- **No emails.** Bitbucket shows an address only when asked about exactly that address (a filter of
  the member list, for workspace administrators). The connector does not know the addresses of the people
  in Rudix, so it cannot ask. Members link their own Bitbucket account (Profile, Linked accounts);
  Rudix then keeps their Bitbucket id. Without a link, documents of private repositories are open to
  owners and admins of the organization only, unless an admin opens the source for everybody.
- **Linking and permissions.** Bitbucket gives every token the permissions of the consumer, so the
  consent page of a member shows all three. Rudix makes one call (`/user`) and forgets the token at once.
  Because Bitbucket takes no token back, the access stays listed in the member's App authorizations
  until they remove it.

## Limits

1,000 requests per hour for the signed-in person, shared with that person's other tools, counted over
the last hour. A 429 waits as long as the answer says, otherwise 15 minutes.

| Work | Requests |
|---|---|
| Quiet repository, per sync | 4 (3 when it is public) |
| Each wanted file, full pass | 1 |
| Each changed file, delta | 2 |
| Each new or changed pull request | 1 per 100 comments, none without comments |
| A text above 64 KB, or read much later than listed | 1 to 3 more |

A first sync of 3,000 files and pull requests takes about three hours for this reason alone. Choose
repositories with documentation, and leave source code off for large ones.

A chosen repository that was deleted, or that the signed-in person may no longer open, is left out. A full
pass follows, and its documents leave through the usual checks before deletions. When none of the chosen
repositories can be opened, the sync stops with a message and nothing is removed. A single file that
Bitbucket refuses keeps its last text; it is read again when it changes and in every full pass.

The token goes only to `api.bitbucket.org`. Addresses of next pages are followed only there, and no
redirect is followed. Links to items are built for `bitbucket.org`, not taken from answers.

## Before offering it to customers

Atlassian's developer terms say nothing about indexing or AI use, but limit the use of customer data
to what the customer agreed to and to the function of the app (section 9.2), and forbid building a competing
product (section 6). Have this checked before release.

## What the tests cannot prove

The tests use handwritten answers. Try with a real consumer before release:

- sign-in: the name and order of the scopes in the token answer, and whether "Account: Read" adds others;
- that a new, edited, or deleted comment changes `updated_on` of its pull request. If not, it arrives with
  the next full pass;
- that the filter `state IN (...)` replaces the default of open pull requests only;
- that the list of readers holds people who come only through a project or workspace group;
- the wait after a 429: the page about limits names no header for it;
- how deep a folder list may go in a very large repository before Bitbucket gives up.

## Sources

Checked on 2026-12-27:
[API description](https://api.bitbucket.org/swagger.json),
[introduction](https://developer.atlassian.com/cloud/bitbucket/rest/intro/),
[changelog](https://developer.atlassian.com/cloud/bitbucket/changelog/),
[OAuth](https://support.atlassian.com/bitbucket-cloud/docs/use-oauth-on-bitbucket-cloud/),
[OAuth changes of 2026](https://community.developer.atlassian.com/t/oauth-2-0-and-api-authentication-changes-for-bitbucket-cloud/99003),
[request limits](https://support.atlassian.com/bitbucket-cloud/docs/api-request-limits/),
[end of the APIs across workspaces](https://community.developer.atlassian.com/t/bitbucket-cloud-announcing-end-of-life-for-cross-workspace-apis-timeline-next-steps-and-instructions-for-connect-apps/99972),
[end of issues and wikis](https://community.atlassian.com/forums/Bitbucket-articles/Announcing-sunset-of-Bitbucket-Issues-and-Wikis/ba-p/3193882),
[developer terms](https://developer.atlassian.com/platform/marketplace/atlassian-developer-terms/).
