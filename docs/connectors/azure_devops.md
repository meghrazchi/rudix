# Azure DevOps Connector

Provider key and package `azure_devops`. Read-only. Azure DevOps Services only (`dev.azure.com`),
not Azure DevOps Server. Microsoft pages below were checked on 2026-12-27.

## What is synced

From the projects an administrator chooses, all of one organization:

- **Wiki pages** of project wikis and published code wikis, one document per page.
- **Work items** with description, steps to reproduce, acceptance criteria, and up to 1,000
  comments: one document each.
- **Documentation files** of the default branch of every repository: README, CHANGELOG,
  CONTRIBUTING, and Markdown, reStructuredText, AsciiDoc, and text files up to 2 MB. Folders of
  other people's code (`node_modules`, `vendor`, and similar) are left out.
- **Pull requests** with the comments people wrote, only when switched on.

Not synced: source code, attachments, images, work item history, votes and system messages, builds,
test plans, boards, and dashboards. A page of a published code wiki is not read a second time as a
file. Of a code wiki with several published versions, only the first one is read.

## Setup

1. Register an app at **App registrations** in the
   [Microsoft Entra admin center](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade).
   Choose accounts in any organizational directory: the sign-in uses the `organizations` address.
   Add the Rudix connector callback as a Web redirect URI and create a client secret.
2. Add the delegated permissions of **Azure DevOps** below. Some tenants ask for admin consent.
3. Put the client id and secret in `CONNECTOR_OAUTH_CLIENTS` with provider key `azure_devops`.
4. Connect with a work account that may read the projects. Personal Microsoft accounts do not
   work with [Entra apps](https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/entra-oauth).
   Stakeholder access cannot read repositories of private projects. Conditional access rules of the
   tenant apply to this sign-in. The Azure DevOps policy "Third-party application access through
   OAuth" [does not affect Entra apps](https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/change-application-access-policies).

The older "Azure DevOps OAuth" apps are not used: Microsoft
[takes no new ones since April 2025 and removes them in 2026](https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/azure-devops-oauth).

| Delegated scope | Used for |
|---|---|
| `vso.profile` | The signed-in person's id, organizations, and projects |
| `vso.work` | Work items, comments, queries, recycle bin |
| `vso.wiki` | List of wikis |
| `vso.code` | Files, commits, pull requests; the pages of wikis are files too |
| `offline_access` | Refresh token |

Each `vso` scope is requested as `499b84ac-1321-427f-aa17-267ca6975798/<name>`, Microsoft's id of
Azure DevOps. They are the read scopes, but Microsoft lets `vso.work` and `vso.code` also manage
service hook subscriptions. The connector never calls those addresses. Its two POST calls, a query
and a batch read of work items, change nothing.

| Setting | Asked | Default | Meaning |
|---|---|---|---|
| `projects` | Picked from a list after signing in | none | Up to 100 projects, stored as `<organization>/<project id>` |
| `include_wikis` | Advanced | on | Wiki pages |
| `include_work_items` | Advanced | on | Work items with comments |
| `include_files` | Advanced | on | Documentation files |
| `include_pull_requests` | Advanced | off | Pull requests with comments |
| `history_months` | Advanced | 12 | Work items by last change, pull requests by creation; 1 to 120 |

## Access

| Project | Items |
|---|---|
| Private | `unknown`, which is closed |
| Public | `public()` |
| Any other or missing visibility | `unknown` |

**In a private project every item is `unknown`.** Area paths, repositories, and wikis can each be
closed to members of the project. Those permission lists can only be read with
`vso.security_manage`, which also allows changing them, so the connector does not ask for it. The
members of the project and its teams would be too many readers, so they are not used. In practice
only the person who connects and administrators find these items, unless an administrator opens the
source to everyone in the organization. Before doing that, connect with an account that sees only
what everyone may see.

Everybody on the internet can read a public project, and denied permissions are not enforced in it.
Microsoft's page said so in 2024
([archived copy](https://web.archive.org/web/2024/https://learn.microsoft.com/en-us/azure/devops/organizations/projects/make-project-public?view=azure-devops));
the current one only describes the way back, because
[public projects are retired](https://learn.microsoft.com/en-us/azure/devops/organizations/projects/public-projects-retirement).
When a public project becomes private, the next sync closes all its items.

## Changes

- **Files and wiki pages:** the file list of the last synced commit is compared with the current
  one. Additions, edits, and deletions arrive with the next sync. Another default branch, a removed
  or disabled repository or wiki, or a rewritten history leads to a full pass.
- **Work items:** a fixed query by number and change time, repeated from ten minutes before the last
  run. A new comment changes the time as well. Deletions come from the recycle bin.
- **Pull requests:** every open one is read again in each sync, then those closed since the last one.

Only a full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days) finds: work items that were destroyed
or moved to another project, deletions when the recycle bin cannot be read or holds more than 5,000
entries, new comments on closed pull requests, and items that grew older than the history window.

A chosen project that was deleted or is no longer readable stops the run. Nothing is removed because
of it.

## Limits

Microsoft counts load, not calls:
[200 throughput units in five minutes](https://learn.microsoft.com/en-us/azure/devops/integrate/concepts/rate-limits)
per person. A blocked call (429) waits as `Retry-After` or `X-RateLimit-Reset` says. `Retry-After`
also comes with successful answers: what was read is kept, the page ends, and the next one waits.

The list of files has no pages and no sizes. A repository whose list is larger than 50 MB fails with
a plain message; switch documentation files off for that connection. A file over 2 MB, without text,
or not in UTF-8 is listed without a document.

## Security

- The token goes only to `dev.azure.com` and, for the list of organizations, to
  `app.vssps.visualstudio.com`, both named by
  [Microsoft](https://learn.microsoft.com/en-us/azure/devops/organizations/security/allow-list-ip-url).
  Redirects are not followed and links in answers are not used.
- Organization names must have Microsoft's form, projects and repositories are named by id, and every
  path part is encoded. The query text is fixed; only a number and a time made by the connector go in.
- The connector writes no log of its own and puts no text of documents into errors or sync cursors.
  Email addresses in author fields are left out of documents; the shown names are kept.

## What the tests cannot prove

All answers in the tests are written by hand from the documentation. A test organization must show:

- sign-in and consent, and in which form Entra names the granted scopes;
- that the files of a project wiki are readable with `vso.code`;
- the error names `GitUnresolvableToCommitException` and `GitItemNotFoundException`. If a name
  differs, the run stops with an error; nothing is removed;
- the form of the recycle bin answer, and that a restored work item gets a new change time;
- the order of pull request lists, and real throttling;
- what a project answers in which Boards, Repos, or Wiki is switched off. If it is 403 or 404, the
  run stops until that kind of content is switched off in the settings too.

REST references:
[WIQL](https://learn.microsoft.com/en-us/rest/api/azure/devops/wit/wiql/query-by-wiql?view=azure-devops-rest-7.1),
[work items batch](https://learn.microsoft.com/en-us/rest/api/azure/devops/wit/work-items/get-work-items-batch?view=azure-devops-rest-7.1),
[comments](https://learn.microsoft.com/en-us/rest/api/azure/devops/wit/comments/get-comments?view=azure-devops-rest-7.1),
[recycle bin](https://learn.microsoft.com/en-us/rest/api/azure/devops/wit/recyclebin/get-deleted-work-item-shallow-references?view=azure-devops-rest-7.1),
[wikis](https://learn.microsoft.com/en-us/rest/api/azure/devops/wiki/wikis/list?view=azure-devops-rest-7.1),
[items](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/items/list?view=azure-devops-rest-7.1),
[commits](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/commits/get-commits?view=azure-devops-rest-7.1),
[pull requests](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/pull-requests/get-pull-requests?view=azure-devops-rest-7.1).
