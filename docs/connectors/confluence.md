# Confluence Connector

Read-only sync of Confluence Cloud pages. Provider key: `confluence`.

## What is synced

- Pages (`wiki_page`) of the chosen spaces. The text of the page is ingested as a document.

**Not synced:**

- **Comments are not ingested.** With `include_comments` they are stored as items and listed, but no
  document is made of them: they cannot be searched and are never used in an answer.
- **Attachments are not fetched**, whatever their format. Text inside attached files is not found.
- Blog posts, whiteboards, databases, folders, and embedded pages.
- Pages the connected account cannot open.

## Setup at Atlassian

1. In the [developer console](https://developer.atlassian.com/console/myapps/), create an OAuth 2.0
   (3LO) app, add the Confluence API with all scopes below, and set the callback address
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
2. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` for `confluence`, or for `atlassian`
   to share one app with Jira.
3. Connect in Rudix with an account that can open the spaces to sync and their restricted pages. A page
   below something this account cannot open stays closed.

## Scopes

| Scope | Why |
|---|---|
| `read:confluence-content.all` | Read pages and their view restrictions (required) |
| `search:confluence` | Find pages and changes |
| `read:space:confluence` | List spaces by name, and who has permission to view a space |
| `read:space.permission:confluence` | Roles in a space |
| `read:content.metadata:confluence` | Pages and folders above a page |
| `read:folder:confluence` | View restrictions of folders |
| `read:confluence-groups` | Members of groups, and which groups may use Confluence |
| `read:user:confluence` | Which accounts are active |
| `read:confluence-user` | Which account signed in, also for linked accounts; whether the site is open to the web |
| `offline_access` | Refresh token |

All of them only read. The sign-in asks for the whole list, so the app needs all of them. Rudix no longer
asks for `read:confluence-space.summary`, `read:confluence-content.summary`, and
`readonly:content.attachment:confluence`.

## Settings

After signing in, an admin picks spaces from a list with a search by name or key. Personal spaces are
shown only by a search.

| Setting | Default | Meaning |
|---|---|---|
| `space_keys` | must be chosen | The chosen spaces, each with its site, for example `acme.atlassian.net/DOC`. Keys typed in earlier stay valid |
| `cql_filter` | none | An additional condition in Confluence's query language |
| `include_comments` | off | Lists comments, see above |

**Several sites:** when an account can open several sites, the list shows the spaces of all of them with
the name of the site. One connection reads one site; spaces of two sites are refused with a message, so
connect each site on its own. Without a choice, and for keys without a site, the first site of the
sign-in is used.

## Sync and deletions

- Changed and new pages arrive with the next sync.
- Moves and deletions arrive only with a full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days, or
  with a full sync by hand).

## Access

A reader needs the permission to view the space **and** must pass the view restriction of the page and of
every page and folder above it.

| In Confluence | In Rudix |
|---|---|
| A person or group with permission to view the space, by itself or by a role | These people |
| A role that does not include viewing | Nobody |
| All people with access to Confluence | These people without guests |
| Anonymous access of the space, and the site allows it | Every member who may use the source, also people without a Confluence account; a page with a restriction only its readers |
| View restriction of the page | Only people who are named there, or are in a named group, and may view the space |
| View restrictions above the page | Only people who pass every single one of them |
| Edit restriction | No effect on reading |
| Named, but without access to Confluence, or the account is not active, or it is an app | Nobody |
| Something above the page is hidden from the connected account, or is a whiteboard, database, or embedded page | Nobody but owners, admins, and the person who connected the account |
| Permissions cannot be read, more than 250 entries above a page, or too many restrictions on the way | The same |
| Comments | The readers of their page |

- Rudix keeps one group for each combination of a space and restrictions, and works out its members in
  every sync.
- A person is found by the address Confluence shows, or by a linked account. Atlassian often hides
  addresses: then the person links the Atlassian account once under Profile, Linked accounts.
- Site admins are not treated as readers of everything: only what is written in the space and on the
  page counts.

### When changes arrive

| Change | Arrives |
|---|---|
| Members of a group, permissions or roles of a space, closed accounts | Next sync |
| People or groups in a restriction that Rudix knows already, or that restriction is removed | Next sync |
| Anonymous access of a space is taken away | The next sync notices it, the one after it is a full pass |
| **The first restriction** on a page, or on a page or folder above it, without a change of the text | **Next full pass**, at the latest after `CONNECTOR_SYNC_FULL_PASS_DAYS` days |
| A page is moved below something restricted | Next full pass |

Confluence does not report a new restriction as a change of the page. When a restriction has to work at
once, start a full sync by hand. A page whose text changes gets its readers together with the new text.

## Upgrade of older connections

Connections from before this version keep their settings and documents, and go on without a new sign-in.
Nobody gains or loses access by the update:

1. Before anybody signs in again, add the new scopes to the app in the developer console. A sign-in asks
   for all of them, and Atlassian can refuse it when the app lacks one.
2. Until then an older connection syncs as before, does not know readers, and cannot list spaces by name;
   the setup page says so.
3. Sign in again. The next sync notices that a full pass is needed, and the one after it is that full
   pass. It stores the readers of every page and does not read unchanged documents again.
4. The connection still only records the readers (policy `record_only`). Who may see its documents is
   decided by collections and roles, as before.
5. Look at `GET /connectors/{id}/source-access`: many unknown pages mean that the connected account cannot
   open something above them.
6. Switch to the permissions of Confluence with `PUT /connectors/{id}/source-access` and the policy
   `enforced`. New connections start `enforced`.

A connection without a choice goes on syncing every space the account can open on the first site. As soon
as something is chosen, only that is synced and the rest is removed.

## Limits

- Rudix asks once per page for what is above it. A full pass of a large site therefore takes longer than
  before; rate limits of Atlassian are waited for.
- When a group cannot be read for 7 days (`CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS`), its members lose
  access.
- At most 100 spaces of a connection count as open to everybody; pages of further ones go to people with
  access to Confluence.

## Not verified

Tests run against a simulated service, see [the table](./TEST_COVERAGE.md). They cannot show:

- how the permission to view is written in the list of roles; a role that is written in another way adds
  nobody and takes nothing away;
- whether the older list of space permissions stays complete for sites that use roles;
- whether the list of groups with access to Confluence names every group, and how guests are marked;
- the exact answer about anonymous access of a site;
- the real number of requests Atlassian allows, and the speed with many pages.

Atlassian publishes the address that takes a token back, but not the body it expects; Rudix sends the
standard form.

The [live check](./LIVE_CHECK.md) helps with one site of your own.

## Provider pages

- [REST API v2](https://developer.atlassian.com/cloud/confluence/rest/v2/intro/),
  [REST API v1](https://developer.atlassian.com/cloud/confluence/rest/v1/intro/)
- [Content permissions in v2 and the end of the older restriction calls](https://community.developer.atlassian.com/t/new-confluence-v2-content-permissions-rest-apis/103298)
- [Classes of people](https://support.atlassian.com/confluence-cloud/docs/what-are-user-classes/)
- [Changelog](https://developer.atlassian.com/cloud/confluence/changelog/)
