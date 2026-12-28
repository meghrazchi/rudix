# Live check of a connector with a real account

The [tests against simulated services](./TEST_COVERAGE.md) need no account. This optional check is
for later, when you have one. It never runs in CI and never changes anything at the service.

Terms of free accounts change. The pages linked here were read in December 2026.

## Two ways

**In Rudix (recommended).** Register an app at the provider, put its client into
`CONNECTOR_OAUTH_CLIENTS` (see [Connector Platform](../16_CONNECTOR_PLATFORM.md)), connect, choose
what to sync, and press **Check connection**. This also proves the sign-in, the callback address,
and the scopes, which a copied token cannot.

**On the command line**, with an access token:

```bash
cd backend
export CONNECTOR_LIVE_TOKEN=...        # or --credentials FILE, outside the repository
export CONNECTOR_LIVE_SETTINGS='{"repositories": ["my-org/my-repo"]}'
PYTHONPATH=. .venv/bin/python scripts/connector_live_check.py --provider github --items 3
```

A source without OAuth, such as Amazon S3, takes `CONNECTOR_LIVE_KEY` instead of the token: a JSON
object with the fields of its page.

It lists a few items, reads at most as many, and prints one line per step with `ok` or `failed` and
an error code. It prints no token, name, or text, and stores nothing. The file has the form
`{"access_token": "...", "settings": {...}}`, or `"key": {...}` instead of the token. Remove the
variables and revoke the token or key afterwards.

| Exit code | Meaning |
| --- | --- |
| 0 | Every step worked |
| 1 | A step failed; the code says which kind: `auth_error`, `permission_denied`, `rate_limit`, `source_timeout`, `source_unavailable`, `sync_error` |
| 2 | Not started: token, key, or settings are missing |

Use an account made for this, with a few harmless items: one text, one file, one item only a
second person may open.

## Accounts

| Provider | Free account to test with | Good to know |
| --- | --- | --- |
| Amazon S3 | An AWS account | Requests and traffic can cost a little |
| Box | [Free developer account](https://developer.box.com/guides/getting-started/first-application) | Uses an email address without a Box account |
| Confluence, Jira | [Free developer instance](https://developer.atlassian.com/platform/marketplace/getting-started/) with both products | Few users, no support, Atlassian may delete it |
| Dropbox | Any free Dropbox account and an app in the [App Console](https://www.dropbox.com/developers/console/apps) | Team spaces need a team plan |
| GitHub | Any free GitHub account with an own repository | |
| Google Drive | Any free Google account and a [Google Cloud project](https://developers.google.com/workspace/guides/create-project) | Shared drives need Google Workspace |
| HubSpot | [Developer test account](https://developers.hubspot.com/docs/getting-started/account-types), up to 10 | |
| Microsoft SharePoint, OneDrive, Teams | **None for everybody.** The [Microsoft 365 Developer Program](https://learn.microsoft.com/en-us/office/developer-program/microsoft-365-developer-program-faq) gives a sandbox to those who qualify, such as subscribers of Visual Studio Professional or Enterprise and some partners | Otherwise a paid or trial tenant is needed |
| Notion | Any free Notion workspace | |
| Salesforce | [Developer Edition](https://developer.salesforce.com/signup) | [Removed after 45 days without a sign-in](https://help.salesforce.com/s/articleView?id=sf.admin_de_org_expiration.htm&type=5) |
| ServiceNow | [Personal developer instance](https://developer.servicenow.com/) | Sleeps when it is not used, given to somebody else after ten days without use |
| Slack | [Developer sandbox](https://docs.slack.dev/tools/developer-sandboxes/) of the free developer program | Archived after a time; the page has the limits |
| Zendesk | [14-day trial](https://developer.zendesk.com/documentation/api-basics/getting-started/getting-a-trial-or-sponsored-account-for-development/) | A lasting sponsored account is for Marketplace partners |

## Per provider

"Settings" are what `CONNECTOR_LIVE_SETTINGS` needs at least. The scopes of the app are in the page
of each connector.

### Amazon S3

Create a bucket with a few files and a key as in [the Amazon S3 page](./amazon_s3.md).

`CONNECTOR_LIVE_KEY`: `{"access_key_id": "...", "secret_access_key": "...", "region": "...", "bucket": "..."}`.
Settings: `{}` or `{"prefix": "<folder>"}`

### Box

1. Open the [Developer Console](https://account.box.com/developers/console), create an app with
   user authentication (OAuth 2.0), and enable the scopes of [the Box page](./box.md).
2. For the command line, generate a
   [developer token](https://developer.box.com/guides/authentication/tokens/developer-tokens/).
   It works for 60 minutes.

Settings: `{"folder_ids": ["<number at the end of the folder address>"]}`

### Confluence and Jira

1. Create the free instance and a page or an issue in it.
2. In the [developer console](https://developer.atlassian.com/console/myapps/), create an OAuth 2.0
   (3LO) app, add the scopes, and set the callback address.
3. Connect in Rudix and use Check connection. Atlassian shows no token to copy; an API token of a
   person does not work here, because Rudix signs in with OAuth.

Settings for a token of your own: Confluence `{}` or `{"space_keys": ["<site>.atlassian.net/DOC"]}`, Jira
`{"project_keys": ["<site>.atlassian.net/ABC"]}`. For Confluence also restrict a page and a folder
above another page, and compare the readers after a full sync.

### Dropbox

1. Create a scoped app in the App Console and enable the scopes of [the Dropbox page](./dropbox.md).
2. For the command line, press **Generate access token** on the Settings tab
   ([OAuth guide](https://www.dropbox.com/developers/reference/oauth-guide)). Scopes have to be
   enabled before.

Settings: `{"folders": ["id:<folder id>"]}`

### GitHub

1. Create a GitHub App as described in [the GitHub page](./github.md) and install it on one
   repository.
2. For the command line, get a user access token with the
   [device flow](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app).

Settings: `{"repositories": ["<owner>/<name>"]}`

### Google Drive

1. In the Google Cloud project, enable the Drive API, set up the consent screen, add your own
   address as a test user, and create an OAuth client of the type web application, as in
   [the Google Drive page](./google_drive.md).
2. For the command line, the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground/)
   gives a token for `https://www.googleapis.com/auth/drive.readonly`.
3. To see readers, use files that the account may edit. Groups need Google Workspace, the Admin SDK
   API, and the two Directory scopes of the page.

An app in the state "Testing" is enough for a check. This scope needs a review by Google before
other people can use the app.

Settings: `{"folder_ids": ["<id at the end of the folder or shared drive address>"]}`

### HubSpot

1. Create a developer test account and an app with the scopes of [the HubSpot page](./hubspot.md).
2. For the command line, a
   [private app](https://developers.hubspot.com/docs/apps/legacy-apps/private-apps/overview) with the
   same scopes shows its access token on the Auth tab.

Settings: `{"hub_id": "<number of the account>"}`

### Microsoft SharePoint, OneDrive, and Teams

1. Register an app in Microsoft Entra with the callback address and the delegated permissions of
   [the Teams page](./microsoft_teams.md), or those of
   [the SharePoint page](./microsoft_sharepoint_onedrive.md). An administrator of the tenant has to consent;
   for SharePoint only to the permissions for groups.
2. For the command line, [Graph Explorer](https://learn.microsoft.com/en-us/graph/graph-explorer/graph-explorer-features)
   shows a token on its Access token tab, after you consented to the same permissions there.

Settings: `{"site_ids": ["site:<site id>"]}` for SharePoint, `{"channel_ids": ["<team id>/<channel id>"]}`
for Teams.

### Notion

1. Create a connection in the [developer portal](https://app.notion.com/developers/connections) and
   share a test page with it.
2. For the command line, an
   [internal connection](https://developers.notion.com/guides/get-started/internal-connections)
   shows its token on the Configuration tab.

Settings: `{}` or `{"page_ids": ["page:<page id>"]}`

### Salesforce

1. Sign up for a Developer Edition and create an app with the scopes of
   [the Salesforce page](./salesforce.md).
2. Connect in Rudix and use Check connection.

Settings for a token of your own: `{"my_domain": "<name>", "instance_url": "https://<name>.my.salesforce.com"}`

### ServiceNow

1. Request a personal developer instance and add an OAuth application as described in
   [the ServiceNow page](./servicenow.md).
2. Connect in Rudix and use Check connection.

Settings for a token of your own: `{"instance": "<name>"}`

### Slack

1. In a sandbox or a workspace of your own, create an app from the manifest or scopes of
   [the Slack page](./slack.md), and install it.
2. For the command line, copy the bot token (it begins with `xoxb-`) from OAuth & Permissions, and
   invite the bot to a test channel.

Settings: `{"channel_ids": ["<channel id>"], "team_id": "<workspace id>"}`

### Zendesk

1. Start a trial and create an OAuth client with the scope `read`, as in
   [the Zendesk page](./zendesk.md).
2. Connect in Rudix and use Check connection.

Settings for a token of your own: `{"subdomain": "<name>"}`
