# Jira Cloud connector

Provider key `jira`. Read-only. Package: `backend/app/domains/connectors/providers/jira/`.

## What is synced

- **Issue** (`issue`): one text document with the summary, key, type, status category,
  resolution, labels, components, fix versions, parent, links to other issues (type and key),
  the description, and all comments.
- **Attachment** (`attachment`), only when chosen: PDF, Word (`.docx`), text, Markdown, log,
  CSV, and JSON files up to 25 MB. Images and other files are left out.

Left out of the text: comments that only a role or group can see, and internal notes of service
projects. Archived projects are not searched by Jira, so their issues leave with the next full
pass.

**What costs an embedding.** The hash covers exactly the text. The exact status, assignee,
reporter, priority, and due date are metadata only: they change often, and each change would
embed the whole issue again. The status category ("To do", "In progress", "Done") and the
resolution are in the text, because "is it done?" is a common question and they change only a
few times in the life of an issue.

## Setup

1. As the person who runs Rudix, open the
   [Atlassian developer console](https://developer.atlassian.com/console/myapps/) and create an
   **OAuth 2.0 integration**. An app that Confluence already uses can be extended instead.
2. Under **Permissions**, add the Jira API with the scopes below, classic and granular.
3. Under **Authorization**, set the callback URL of Rudix.
4. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `jira`. Without an entry, the
   one for `atlassian` is used.
5. Connect with an account that has the global permission **Administer Jira** and can browse the
   projects. With less, issues sync but their readers stay `unknown` (see Access).
6. Pick the projects from the list and start. Everything else has a default.

| Scope | Why |
|---|---|
| `read:jira-work` (required) | Issues, comments, attachments, projects, permission schemes, roles |
| `read:jira-user` | Time zone of the signed-in person, used in queries; the account of a member who links it |
| `read:group:jira`, `read:user:jira`, `read:avatar:jira` | Members of groups |
| `read:issue-security-level:jira`, `read:project-role:jira`, `read:field:jira`, `read:user:jira` | Members of security levels |
| `offline_access` | Refresh token |

The classic scope for the last two calls is `manage:jira-configuration`, which can also change
Jira. The granular scopes only read; Atlassian marks them as beta.

## Settings

| Field | Meaning |
|---|---|
| `project_keys` | Picked from the list, 1 to 50, such as `acme.atlassian.net/ABC`. A key alone works when the sign-in covers one site. Empty is an error, never "everything" |
| `include_attachments` | Advanced, off by default |
| `history_months` | Advanced. Issues changed in this time, 1 to 120, default 12 |
| `jql_filter` | Advanced, empty by default. Narrows the projects. `ORDER BY` and unbalanced brackets or quotes are refused |

A sign-in can cover several Jira sites. The list then shows the projects of all of them with
the site's address. One connection reads one site: projects of two sites are refused when the
sync starts.

The filter is put in brackets behind the project restriction. In addition, an issue of any other
project in an answer stops the sync.

## Changes

- A delta reads issues updated since the start of the run before, minus 15 minutes. JQL reads
  times in the time zone of the signed-in person, to the minute. When that zone is not known,
  the time is moved back 12 more hours, so nothing is missed.
- Deleted issues, issues moved out of the chosen projects, deleted attachments, and issues that
  became older than the history are found by the full pass, every
  `CONNECTOR_SYNC_FULL_PASS_DAYS` days.
- Changed settings start a full pass.
- A project that is not found stops the sync. Going on would remove its documents.

## Access

An issue is open to people with the project permission **Browse projects** and, if it has a
security level, who are also in that level.

| In Jira | In Rudix |
|---|---|
| "Public" or "Any logged in user" may browse, and no level | `public_in_source` |
| Groups, roles, single users, project lead | `restricted`, through a group that the connector defines per project or level |
| Reporter or assignee of the issue | `restricted`, that person |
| Security level | People who are in the level and may browse the project |
| Customers of a service portal | Not a reader: they cannot open Jira itself |

The people behind roles and groups are read again at the end of every run, so a removed member
loses access without touching the issues. Members of a Jira group are read once per run and
kept in memory for at most 15 minutes, separately for each connection. When the permission
scheme or the levels change in a way that changes reader lists, the next delta reads the whole
project again.

Access is `unknown` (closed) when:

- the signed-in person may not read the permission scheme or the level members;
- the only holders are of a kind that cannot be resolved: access to one Jira product, or a user
  or group named in a custom field. Next to other holders, they are left out;
- an issue of a team-managed project is restricted to roles, or Jira does not say whether it is.
  The field (`issuerestriction`) is not documented by Atlassian;
- for attachments: the issue has a restricted comment with a file in it. Jira does not say which
  file belongs to it.

The security level is read again with the text of an issue. When it got a level after it was
listed, only readers whom both allow get the new text, usually nobody until the next sync. The
rules of the project behind it are read again at most once a minute.

**Emails.** Atlassian gives an app the email address of the person who signed in, not of others.
Other people link their own account (Profile, Linked accounts) before they find restricted issues. The account must have
access to the connected site; app and portal accounts cannot be linked.

Atlassian keeps one permission per account and app, and a new sign-in replaces it. Rudix therefore
offers no link to owners, admins, and people who made or last
signed in a connection of this provider, and does not link an account that a connection of the
organization uses. Use a dedicated account for the connection, also when several organizations share
a deployment: a second sign-in with the same account can end it.

## Limits

- Atlassian counts points per hour for each app: 65,000 by default, shared by all customers of
  that app. A request costs one point, and each person read from a group two. Per second, a Free
  site allows 25 reads and a paid site 100. The wait time of a 429 answer is honored.
- The search puts at most 20 comments into an issue. Longer discussions take one more request
  per 100 comments.
- A page token is valid for seven days. A run that is resumed later fails and must start again.
- Atlassian requires apps that store personal data to report the stored account ids, by default
  every seven days
  ([user privacy guide](https://developer.atlassian.com/cloud/jira/platform/user-privacy-developer-guide/)).
  Readers and comment authors are such data. Rudix does not do that yet.

## What the tests cannot prove

The tests use handwritten answers. They do not show that the sign-in works with this mix of
scopes, that Jira fills `issuerestriction`, `security`, and `jsdPublic` in search answers as
expected, that attachments are sent without a redirect through the API host, or how fast a large
site is. Try these with a test site before enabling the connector for customers.

## Sources

Read on 2026-12-27:

- [Jira REST API v3](https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/) and its
  OpenAPI file, for endpoints, scopes, and holder types
- [OAuth 2.0 (3LO) apps](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/)
- [Scopes](https://developer.atlassian.com/cloud/jira/platform/scopes-for-oauth-2-3LO-and-forge-apps/)
- [Rate limiting](https://developer.atlassian.com/cloud/jira/platform/rate-limiting/)
- [Profile visibility](https://developer.atlassian.com/cloud/jira/platform/profile-visibility/)
- [JQL fields](https://support.atlassian.com/jira-software-cloud/docs/jql-fields/)
- [Search with JQL](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html)
