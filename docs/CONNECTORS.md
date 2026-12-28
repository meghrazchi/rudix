# Connectors

This page is generated from the code. Do not edit it; run `make connector-catalog` after a change.

A connector brings the content of another service into Rudix, so that people can search it and get
answers with citations that link back to the source. Rudix has 54 connectors.

## Good to know

- **Read only.** A connector never creates, changes, or deletes content at the source.
- **Separate organizations.** Every connection, item, and document belongs to one organization and
  is never shown to another one.
- **Permissions.** Where the source tells who may read an item, Rudix follows it for new
  connections: people find only what they may open there. Owners and admins of the organization can
  see everything that is synced. See [Who may read](#who-may-read).
- **You choose the content.** An administrator picks what is synced. Changes and deletions follow
  with later syncs; the page of each connector says when.

## Connect a source in three steps

1. **Prepare the sign-in.** For a source with OAuth, the operator of the Rudix server registers an
   app at the provider once, puts its client id and secret into `CONNECTOR_OAUTH_CLIENTS` (see
   [`.env.example`](../.env.example)), and restarts the backend. In production this setting and
   `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` belong in a secret manager. For the other sources an
   administrator creates a key at the provider, and no app is needed.
2. **Sign in.** An owner or admin opens **Connectors** in Rudix, picks the source, and signs in or
   enters the key. Tokens and keys are stored encrypted.
3. **Choose what to sync** and start. Every other setting has a default.

The page of each connector has the scopes, the settings, and the callback address. Running and
fixing syncs is described in the [operations runbook](./17_CONNECTOR_OPERATIONS_RUNBOOK.md).

## Before you rely on a connector

- **Not yet tried with real accounts.** Every connector is tested against a simulated service that
  is written from the provider's API documentation: [what is tested](./connectors/TEST_COVERAGE.md).
  Start with a small, harmless selection, and use the
  [live check](./connectors/LIVE_CHECK.md) with an account of your own.
- **Terms of the provider.** Check them before you offer a connector to customers. These pages name
  terms to read first: [Aha!](./connectors/aha.md), [Airtable](./connectors/airtable.md), [Basecamp](./connectors/basecamp.md), [Bitbucket](./connectors/bitbucket.md), [Canva](./connectors/canva.md), [ClickUp](./connectors/clickup.md), [Coda](./connectors/coda.md), [Discourse](./connectors/discourse.md), [Freshdesk](./connectors/freshdesk.md), [Freshservice](./connectors/freshservice.md), [Front](./connectors/front.md), [GitBook](./connectors/gitbook.md), [GitLab](./connectors/gitlab.md), [Gong](./connectors/gong.md), [Guru](./connectors/guru.md), [Help Scout](./connectors/help_scout.md), [Intercom](./connectors/intercom.md), [Microsoft Dynamics 365](./connectors/dynamics_365.md), [Miro](./connectors/miro.md), [Pipedrive](./connectors/pipedrive.md), [Productboard](./connectors/productboard.md), [Slack](./connectors/slack.md), [Smartsheet](./connectors/smartsheet.md), [Stack Overflow Internal](./connectors/stack_overflow.md), [Trello](./connectors/trello.md), [Wrike](./connectors/wrike.md), [Zendesk](./connectors/zendesk.md), [Zoho CRM](./connectors/zoho_crm.md).
  That a connector is not in this list does not mean that its terms were cleared.

## Who may read

The last column of the tables says whether the source tells Rudix who may read an item.

| Value | What it means in Rudix |
| --- | --- |
| Yes | Only the people who may open the item at the source find it. An item whose readers the source does not tell stays closed; with some sources, such as Wrike, that is most items at first |
| No, closed | The source does not tell. Only owners, admins, and the person who connected it find the content, until an administrator opens the source to all members; read its page before that. What the source shows to everybody can be open, such as public Azure DevOps projects |
| No, Rudix decides | The connector does not report readers. Everybody whose role may view documents finds the content; narrow it with collections and access rules |
| Public | The content is open on the internet, so everybody in the organization finds it |

People are matched by the email address the source reports. For Basecamp, Bitbucket, Box, Confluence, Dropbox, GitHub, GitLab, Jira, Microsoft SharePoint / OneDrive, Microsoft Teams, Miro, monday.com, Salesforce, ServiceNow, Slack, and Zendesk, members can also link
their own account under **Profile, Linked accounts**. Details:
[Authorization system](./22_AUTHORIZATION_SYSTEM.md), "Source Access".

## All connectors

"Optional" content is off until an administrator turns it on.

### Files and storage

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Amazon S3](./connectors/amazon_s3.md) | Documents in one bucket or folder | Key: Access key ID, Secret access key, Region, Bucket ([where to get it](https://console.aws.amazon.com/iam/home#/users)) | No, closed |
| [Azure Blob Storage](./connectors/azure_blob_storage.md) | Documents in the chosen containers | Key: SAS URL ([where to get it](https://portal.azure.com/#browse/Microsoft.Storage%2FStorageAccounts)) | No, closed |
| [Box](./connectors/box.md) | Documents in the chosen folders | OAuth ([app settings](https://account.box.com/developers/console)) | Yes |
| [DocuSign](./connectors/docusign.md) | Completed envelopes and their documents | OAuth ([app settings](https://admindemo.docusign.com/authenticate?goTo=appsAndKeys)) | Yes |
| [Dropbox](./connectors/dropbox.md) | Documents in the chosen folders | OAuth ([app settings](https://www.dropbox.com/developers/apps)) | Yes |
| [Egnyte](./connectors/egnyte.md) | Documents in the chosen shared folders | OAuth ([app settings](https://developers.egnyte.com/my-apps)) | Yes |
| [Google Cloud Storage](./connectors/google_cloud_storage.md) | Documents in one bucket or folder | OAuth ([app settings](https://console.cloud.google.com/apis/credentials)) | No, closed |
| [Google Drive](./connectors/google_drive.md) | Google Docs, Sheets, and Slides, and PDF, Word, and text files | OAuth ([app settings](https://console.cloud.google.com/apis/credentials)) | Yes |
| [Microsoft SharePoint / OneDrive](./connectors/microsoft_sharepoint_onedrive.md) | Word, Excel, PowerPoint, PDF, and text files of the chosen sites and folders | OAuth ([app settings](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)) | Yes |

### Documents and wikis

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Coda](./connectors/coda.md) | Pages and table rows of the chosen docs | Key: API token ([where to get it](https://coda.io/account)) | Yes |
| [Confluence](./connectors/confluence.md) | Pages of the chosen spaces | OAuth ([app settings](https://developer.atlassian.com/console/myapps/)) | Yes |
| [Contentful](./connectors/contentful.md) | Published entries of the chosen content types; files optional | Key: Space ID, Environment ID, Data region, Content Delivery API access token ([where to get it](https://app.contentful.com/deeplink?link=api)) | No, closed |
| [GitBook](./connectors/gitbook.md) | Pages of the chosen spaces and collections | Key: API token ([where to get it](https://app.gitbook.com/account/developer)) | Yes |
| [Guru](./connectors/guru.md) | Published cards of the chosen collections | Key: Guru email address, User token ([where to get it](https://help.getguru.com/docs/gurus-api)) | Yes |
| [Notion](./connectors/notion.md) | Chosen pages and databases with everything below them | OAuth ([app settings](https://app.notion.com/developers/connections)) | No, closed |

### Projects and tasks

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Aha!](./connectors/aha.md) | Features, epics, releases, goals, and documents; ideas optional | OAuth ([app settings](https://secure.aha.io/oauth/applications)) | Yes |
| [Airtable](./connectors/airtable.md) | Records and attached files of the chosen bases | OAuth ([app settings](https://airtable.com/create/oauth)) | Yes |
| [Asana](./connectors/asana.md) | Projects, tasks with comments, and files of the chosen projects | OAuth ([app settings](https://app.asana.com/0/my-apps)) | Yes |
| [Basecamp](./connectors/basecamp.md) | Messages, documents, to-dos, and files of the chosen projects | OAuth ([app settings](https://launchpad.37signals.com/integrations)) | Yes |
| [ClickUp](./connectors/clickup.md) | Tasks with comments and files of the chosen spaces; Docs optional | OAuth ([app settings](https://developer.clickup.com/docs/authentication)) | Yes |
| [Jira](./connectors/jira.md) | Issues with comments of the chosen projects; attachments optional | OAuth ([app settings](https://developer.atlassian.com/console/myapps/)) | Yes |
| [Linear](./connectors/linear.md) | Issues, projects, and documents of the chosen teams | OAuth ([app settings](https://linear.app/settings/api/applications/new)) | Yes |
| [monday.com](./connectors/monday.md) | Items with updates, docs, and files of the chosen boards | OAuth ([app settings](https://developer.monday.com/apps/docs/the-developer-center)) | Yes |
| [Productboard](./connectors/productboard.md) | Products, features, objectives, and releases; notes optional | OAuth ([app settings](https://app.productboard.com/oauth2/applications)) | No, closed |
| [Shortcut](./connectors/shortcut.md) | Stories, epics, iterations, and objectives | Key: Read-only API token ([where to get it](https://app.shortcut.com/settings/account/api-tokens)) | Yes |
| [Smartsheet](./connectors/smartsheet.md) | Rows, discussions, and attached files of the chosen sheets | OAuth ([app settings](https://developers.smartsheet.com/register)) | Yes |
| [Trello](./connectors/trello.md) | Open cards with comments and files of the chosen boards | Key: API key, Token ([where to get it](https://trello.com/apps/admin)) | Yes |
| [Wrike](./connectors/wrike.md) | Tasks, projects, and files of the chosen locations | OAuth ([app settings](https://www.wrike.com/appconsole.htm?#/api)) | Yes |

### Customer support and service desk

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Freshdesk](./connectors/freshdesk.md) | Solution articles; tickets optional | Key: Freshdesk subdomain, API key ([where to get it](https://support.freshdesk.com/support/solutions/articles/215517)) | Yes |
| [Freshservice](./connectors/freshservice.md) | Solution articles; tickets optional | Key: Freshservice subdomain, API key ([where to get it](https://api.freshservice.com/#authentication)) | Yes |
| [Front](./connectors/front.md) | Knowledge base articles; conversations of shared inboxes optional | OAuth ([app settings](https://dev.frontapp.com/docs/create-and-manage-apps)) | Yes |
| [Help Scout](./connectors/help_scout.md) | Docs articles; conversations of shared inboxes optional | Key: Docs API key, App ID, App secret ([where to get it](https://developer.helpscout.com/mailbox-api/overview/authentication/)) | Yes |
| [Intercom](./connectors/intercom.md) | Help center and internal articles; closed conversations optional | OAuth ([app settings](https://app.intercom.com/a/apps/_/developer-hub)) | Yes |
| [ServiceNow](./connectors/servicenow.md) | Knowledge articles and incidents; problems and changes optional | OAuth ([app settings](https://www.servicenow.com/docs/r/platform-security/authentication/t_CreateEndpointforExternalClients.html)) | Yes |
| [Zendesk](./connectors/zendesk.md) | Help center articles and tickets | OAuth ([app settings](https://support.zendesk.com/hc/en-us/articles/4408845965210)) | Yes |

### Sales and customers

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Gong](./connectors/gong.md) | Transcripts of recorded calls | OAuth ([app settings](https://app.gong.io/company/api)) | Yes |
| [HubSpot](./connectors/hubspot.md) | Companies, deals, and tickets with their notes | OAuth ([app settings](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth)) | Yes |
| [Microsoft Dynamics 365](./connectors/dynamics_365.md) | Knowledge articles; cases, accounts, and opportunities optional | Key: Environment address, Directory (tenant) ID, Application (client) ID, Client secret ([where to get it](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)) | Yes |
| [Pipedrive](./connectors/pipedrive.md) | Deals, organizations, and leads with notes and files | OAuth ([app settings](https://app.pipedrive.com/developer-hub)) | Yes |
| [Salesforce](./connectors/salesforce.md) | Knowledge articles, cases, accounts, and opportunities | OAuth ([app settings](https://login.salesforce.com/lightning/setup/SetupOneHome/home)) | Yes |
| [Zoho CRM](./connectors/zoho_crm.md) | Deals, accounts, leads, and solutions with their notes | OAuth ([app settings](https://api-console.zoho.com/)) | Yes |

### Software development

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Azure DevOps](./connectors/azure_devops.md) | Wiki pages, work items, and documentation; pull requests optional | OAuth ([app settings](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)) | No, closed |
| [Bitbucket](./connectors/bitbucket.md) | Pull requests and documentation; source code optional | OAuth ([app settings](https://bitbucket.org/account/workspaces/)) | Yes |
| [GitHub](./connectors/github.md) | Issues, pull requests, and documentation; source code optional | OAuth ([app settings](https://github.com/settings/apps/new)) | Yes |
| [GitLab](./connectors/gitlab.md) | Issues, merge requests, wikis, and documentation; source code optional | OAuth ([app settings](https://gitlab.com/-/user_settings/applications)) | Yes |
| [Stack Overflow Internal](./connectors/stack_overflow.md) | Questions with answers, articles, and collections | Key: Team address, Access token ([where to get it](https://support.stackenterprise.co/support/solutions/articles/22000294559)) | Yes |

### Messages, meetings, and forums

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Discourse](./connectors/discourse.md) | Topics of the chosen categories | Key: Forum address, API user, API key ([where to get it](https://meta.discourse.org/t/create-and-configure-an-api-key/230124)) | Yes |
| [Microsoft Teams](./connectors/microsoft_teams.md) | Posts and replies in the chosen standard channels | OAuth ([app settings](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)) | Yes |
| [Slack](./connectors/slack.md) | Messages, threads, and files of the chosen channels | OAuth ([app settings](https://api.slack.com/apps)) | Yes |
| [Zoom](./connectors/zoom.md) | Transcripts of the cloud recordings of the person who signs in | OAuth ([app settings](https://marketplace.zoom.us/)) | Yes |

### Design and whiteboards

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Canva](./connectors/canva.md) | Text of the designs in the chosen folders | OAuth ([app settings](https://www.canva.com/developers/apps)) | No, closed |
| [Figma](./connectors/figma.md) | Text and comments of design files | OAuth ([app settings](https://www.figma.com/developers/apps)) | No, closed |
| [Miro](./connectors/miro.md) | Text and uploaded files of the chosen boards | OAuth ([app settings](https://miro.com/app/settings/user-profile/apps)) | Yes |

### Websites

| Connector | What can be searched | Sign-in | Tells who may read |
| --- | --- | --- | --- |
| [Web pages](./connectors/web_pages.md) | Pages of a public website | No sign-in: Website address | Public |

## Build another one

[Building a connector](./39_BUILDING_A_CONNECTOR.md) describes the contract, the simulated service,
and the tests.
