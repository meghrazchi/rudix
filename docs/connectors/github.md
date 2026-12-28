# GitHub Connector

Read-only sync of chosen github.com repositories. Provider key: `github`. Code:
`backend/app/domains/connectors/providers/github/`. Contract:
[Building a Connector](../39_BUILDING_A_CONNECTOR.md).

## What is synced

| Content | Item type | Document |
|---|---|---|
| Markdown and text files of the default branch (`md`, `mdx`, `txt`, `rst`, `adoc`, and README, CHANGELOG, CONTRIBUTING without an ending) | `cloud_file` | The file |
| Issues | `issue` | Title, state, author, description, comments |
| Pull requests | `issue` (`kind: pull_request` in the metadata) | The same, plus review summaries and code remarks |
| Source code | `cloud_file` | Only when switched on |

Left out: comments of bots, unsent review drafts, HTML comments in issues, symbolic links,
submodules, Git LFS files, empty files, files above 2 MB, very long paths, and folders such as
`node_modules` and `vendor`. After 1,000 comments of one kind the document says that it was cut.

Wikis, discussions, releases, projects, images, other branches, GitHub Enterprise Server, and
`ghe.com` are not supported.

## Setup at GitHub

1. Open <https://github.com/settings/apps/new> (for an organization:
   <https://github.com/organizations/YOUR-ORG/settings/apps/new>), or Settings, Developer settings, GitHub Apps, New
   GitHub App.
2. Callback URL: the address Rudix shows for connectors. Keep "Expire user authorization tokens"
   on. Switch the webhook off.
3. Repository permissions, all **read-only**: Metadata, Contents, Issues, Pull requests. No
   organization or account permissions.
4. Create the app, copy the client ID, and create a client secret.
5. Install the app on the repositories to sync.
6. Store the client in `CONNECTOR_OAUTH_CLIENTS` under the provider key `github`.
7. Connect in Rudix and pick the repositories from the list. Sign in with an account that can **write** to the chosen repositories. GitHub shows
   the list of readers only to such accounts. With less, documents stay closed (see Access).

Issues is needed also when only pull requests are synced: both come from the same list.

A GitHub App has no permission scopes. The sign-in sends only `scope=offline_access`, which asks
for an expiring token (8 hours) with a refresh token (6 months, replaced at every refresh). The
token reads what both the app and the signed-in person may read.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `repositories` | none | Picked from a list after signing in, at most 500. No sync starts without one |
| `include_issues` | true | |
| `include_pull_requests` | true | |
| `include_source_code` | false | |
| `history_months` | 12 | Issues and pull requests updated in this period (1 to 120). Files: always the current version |

The other settings are under "Advanced". After a change, the next sync only notes that everything
has to be read again, and the one after it is a full pass, which removes what is no longer
selected.

## Changes

- **Issues and pull requests:** by update time, oldest first, with 10 minutes of overlap.
- **Files:** the trees of the last synced commit and the current one are compared. This finds
  edits, renames (removed and added), and deletions, also after a force push. GitHub's compare
  call is not used: it lists at most 300 files.
- If GitHub no longer has the last synced commit, the next run is a full pass.
- **Deleted or moved issues** are not in GitHub's list. The regular full pass
  (`CONNECTOR_SYNC_FULL_PASS_DAYS`) or a manual re-sync removes them.
- A file's time is the time of the commit that was synced, not of its own last edit.

## Access

| Repository | Access |
|---|---|
| Public | `public()` |
| Private or internal, collaborators readable | The repository as a group. Its people: direct and outside collaborators, team members, owners, and members through the base permission |
| Private or internal, collaborators not readable | `unknown()`, which is closed |

- People are read again after every sync, so a removed member needs no change of documents.
- When a repository changes between these modes, the next delta sends all its items again.
- Whether the repository is public is asked again with each text. When it closes between the listing
  and the download, the new text gets only the readers whom both allow.
- For an internal repository, only the listed collaborators get access, not the whole enterprise.
- If another repository takes over a name, the readers of the old one are removed, and the
  next run is a full pass.
- No emails are used. GitHub's documentation does not say that a shown address is verified, so
  members link their own GitHub account (Profile, Linked accounts). Rudix keeps the numeric user id, which is what
  readers are listed by. Nothing has to be changed on the GitHub App: signing in needs no permission.

## Links

The graph reads document text, so each issue document has a `References` line with the full
address of every mentioned issue and pull request (`#12`, `owner/name#12`, or a link). Items and
references both use the `/issues/N` address, which GitHub also opens for pull requests. Jira
keys stay in the text. `references` and `issue_keys` are in the metadata too; no graph code reads
them today.

## Limits

5,000 requests per hour and person, shared with that person's other tools, and 900 points per
minute. A delta costs about five requests per repository; each changed issue costs up to three
more, and its download again as many. A 403 or 429 for a limit waits as long as GitHub says and
is not treated as a missing permission. A repository whose tree needs more than 300 requests stops
with an error.

## What the tests cannot prove

The tests use handwritten answers. Try with a real app before release:

- sign-in, refresh, and the list of readers with a real organization;
- that every edit or deletion of a comment or review changes the issue's update time;
- that the issue list contains pull requests for every combination of app permissions.

Disconnecting revokes the token at GitHub. The app stays installed until it is uninstalled there.

One repository that cannot be read stops the sync of the connection, because a full pass that
leaves it out would remove its documents.

## Sources

Checked on 2026-12-27:
[user access tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app),
[refresh](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens),
[register an app](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app),
[app permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps),
[rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api),
[API versions](https://docs.github.com/en/rest/about-the-rest-api/api-versions) (`2022-11-28` is
supported until 2028-03-10),
[issues](https://docs.github.com/en/rest/issues/issues),
[trees](https://docs.github.com/en/rest/git/trees),
[compare](https://docs.github.com/en/rest/commits/commits),
[contents](https://docs.github.com/en/rest/repos/contents),
[collaborators](https://docs.github.com/en/rest/collaborators/collaborators),
[installations](https://docs.github.com/en/rest/apps/installations),
[users](https://docs.github.com/en/rest/users/users),
[revoke a token](https://docs.github.com/en/rest/apps/oauth-applications),
[terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service).
