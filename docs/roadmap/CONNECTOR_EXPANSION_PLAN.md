# Connector Expansion Plan

Status: in progress since 2026-12-27 (shared base and wave 1 built). Date: 2026-12-26. Code facts below were read on `develop`
(`bda3d535`). Provider limits marked "check" must be confirmed in the provider's current
documentation before that package starts.

## 1. Goal

Add the work apps that companies use most as connectors, through the sync, ingestion, chat,
and graph workflow that exists today. A synced item is found fast, answered from accurately,
linked to related files, and visible only to people who can see it in the source.

## 2. Priority

Usage comes from the Torii Adoption Index, November 2026 edition (October 2026 usage, ranked by
the share of organizations that use an app). It covers Torii's customers, not the whole market,
and shows ranks without percentages.

| Order | Connector | Usage rank | Reason for the place |
|---|---|---|---|
| - | Microsoft 365 and OneDrive, Google Workspace, Confluence (Atlassian), Notion | 4 and 13, 8, 6, 30 | Files and pages connect today; they need source permissions |
| 1 | Slack | 2 | Most used collaboration app without a connector |
| 2 | GitHub | 3 | Most used developer tool; permissions are clear per repository |
| 3 | Jira | 18 (Atlassian: 6) | Earlier code and tests exist in git; links well with Confluence and GitHub |
| 4 | Microsoft Teams | 12 | Shares sign-in with SharePoint; built after Slack because it reuses the thread design |
| 5 | Salesforce | 15 | High value for sales and support; the hardest permissions |
| Later | Zendesk, ServiceNow | not in the top 30 | Build when a customer asks |
| Later | Outlook and Gmail | 20 (Outlook) | Personal mail needs a privacy decision first |

Jira is placed before Teams although it ranks lower on its own: its suite ranks sixth and much
of the work can be restored. Other high-ranked apps (AI assistants, Zoom, browsers, design and
cloud consoles) hold little text that helps answers, or need separate features.

### Fifty connectors in five waves (decided 2026-12-27)

Ten connectors are built at a time, one branch and one pull request each. The next wave starts
when the previous one is merged. Zoom, Figma, AWS, Google Cloud, Canva and DocuSign are placed by
the usage ranking above; that ranking ends at place 30, so the order below it is a judgement of
how much useful text an app holds, not a measured rank.

| Wave | Connectors |
|---|---|
| 1 | Slack, GitHub, Jira, Microsoft Teams, Salesforce, Zendesk, ServiceNow, HubSpot, Dropbox, Box |
| 2 | Zoom, Figma, Amazon S3, Google Cloud Storage, DocuSign, Asana, monday.com, GitLab, Linear, Azure DevOps |
| 3 | Airtable, Intercom, Trello, ClickUp, Bitbucket, Freshdesk, Gong, Miro, Smartsheet, Azure Blob Storage |
| 4 | Freshservice, Guru, Coda, Canva, Dynamics 365, Pipedrive, Front, Egnyte, Stack Overflow Internal, web pages (sitemap) |
| 5 | Zoho CRM, Help Scout, Productboard, Aha!, Basecamp, Wrike, Contentful, GitBook, Discourse, Shortcut |

Gmail and Outlook stay out until the privacy decision about personal mail is made. Slack is built
but must not be offered to customers before its API terms are cleared (see
`docs/connectors/slack.md`).

### Decisions made while building the base

- Readers are stored in new tables (`external_principals`, `external_group_members`,
  `external_item_access`, `external_item_readers`), not in `source_acl_mappings`: rows there switch
  on the older connection-wide rule.
- The switch is per connection (`source_access_policy`), not one flag per organization, so an admin
  can check the report of one source and enforce it alone.

## 3. What has to change first (package C0)

| Finding | Where | Consequence |
|---|---|---|
| Confluence, Google Drive, and Notion mark every item `org_wide` | `providers/*/normalizer.py` | A private page looks public inside the organization |
| No application code writes `source_acl_mappings` | `app/models/authorization.py` | The connector rule of the policy engine finds no list and passes |
| The rule reads people per connection, not per item | `auth/resource_context_builder.py` | One list cannot describe files with different readers |
| `issue` is not in `FILE_ITEM_TYPES` | `services/sync/common.py` | Issues would sync but never become searchable |
| One OAuth client per provider for the whole deployment | `CONNECTOR_OAUTH_CLIENTS` | Customers cannot bring their own Slack or GitHub app |
| File download runs inside the page transaction | `docs/16_CONNECTOR_PLATFORM.md`, known limits | Large pages hold a database connection |

### C0.1 Source permissions

- `NormalizedExternalItem` gets a typed `access` value: `public_in_source`, `restricted` with a
  list of users and groups, or `unknown`. Existing `permissions` stays for display.
- The sync writer stores readers per item in `source_acl_mappings` in the same transaction as
  the item. An unchanged `acl_hash` writes nothing.
- Groups are stored once and expanded to people at sync time, so one membership change does not
  touch every item.
- Readers are matched by the provider's verified email. Jira and GitHub can hide emails, so a
  person can also link their own account in their profile (built, `docs/22`, "Linked accounts"). No
  match means no access.
- `unknown` is closed: only organization admins and the person who connected the source see it.
- Every path uses the same check: search filter, citations, document pages, graph, agents, MCP,
  exports, and cached answers. The permission fingerprint includes item access, so a revoke
  also ends cached answers.
- An admin can choose "everyone in the organization" per source. It is an explicit choice, is
  audited, and is shown on the source.

### C0.2 Shared sync changes

- Text item types: `issue` becomes searchable; new types `thread` and `record`.
- Comments are part of their parent document, not documents of their own.
- `fetch_principals` (optional adapter method) returns groups and members.
- Downloads move out of the page transaction.
- OAuth clients per organization, encrypted like connector credentials, with the deployment
  client as fallback.
- The first sync waits for a confirmed permission review.

### C0.3 Existing connectors

Confluence (space permissions and page restrictions), Google Drive (file permissions and shared
drives), SharePoint and OneDrive (item permissions), Notion. If Notion does not report who can
read a page (check), an admin decides per source.

### C0.4 Safe switch-over

1. Record only: store access, change nothing, and report per source who would lose access.
2. Enforce per organization with a flag. New connections enforce from the start.
3. Rollback: turn the flag off. The stored access stays.

## 4. How a connector fits the current workflow

| Step | Exists today | A new connector adds |
|---|---|---|
| Connect | Provider catalog, OAuth, encrypted credentials | Registration, scopes, setup guide |
| Choose | Source selection, permission review | Listing of channels, repositories, or projects |
| Sync | Schedules, leases, checkpoints, Retry-After, cancel | `list_items`, `delta_sync` |
| Ingest | Malware scan, DLP, duplicates, outbox, chunks, vectors | Clean text with a stable layout |
| Permissions | Policy engine (after C0) | `access` per item, `fetch_principals` |
| Chat | Source scope, citations with a link to the source | Citation label and deep link |
| Graph | Reference, folder, and similarity builders | Links between items |
| Operate | Health, conflicts, audit, metrics | Error mapping |

The sync, chat, and retrieval services get no provider branches.

**Speed and token use.** Only changes are fetched. The text hash decides whether anything is
embedded again, so a status or permission change costs no embedding. Active threads and issues
are re-indexed after a quiet period (default 10 minutes, configurable), not per message.

## 5. Connectors

Defaults for all: read-only scopes, only sources an admin picked, a start date (default 12
months back), bot and system messages left out, and off until enabled.

### C1 Slack

- **Content:** public channels first; private channels in a second step. Direct messages are
  not supported. One document per thread; messages without replies are grouped per channel and
  day. Shared files go through the normal file path.
- **Setup:** a separate app from the existing chat bot, because reading history needs wider
  scopes: `channels:read`, `channels:history`, `users:read`, `users:read.email`, `files:read`;
  later `groups:read` and `groups:history`.
- **Changes:** new messages by timestamp, plus a re-read of recent threads, because a reply does
  not move its parent. Edits and deletions are caught in that window; a weekly full pass covers
  older ones. Slack events can replace polling later.
- **Permissions:** public channel: members of the workspace. Private channel: its members.
- **Limits:** apps distributed outside the Slack Marketplace get 15 messages per request and one
  request per minute for channel history. A customer's own internal app keeps the higher limits.
  So each customer creates their own app from a manifest that Rudix provides.
- **Check first:** Slack's terms on storing and indexing message data.

### C2 GitHub

- **Content:** Markdown and text files, issues, and pull requests with their comments. Source
  code is off by default and chosen per repository.
- **Setup:** a GitHub App with read access to metadata, contents, issues, and pull requests on
  chosen repositories. Installation tokens are short-lived and need a new credential type.
- **Changes:** issues by update time; files by comparing the last synced commit, which also
  reports renames and deletions.
- **Permissions:** repository readers, including team members. Public repositories are open to
  the organization. Most people must link their GitHub account, because emails are often hidden.
- **Links:** pull request to issue, issue to issue, and Jira keys in titles and text.

### C3 Jira

- **Content:** issues with description, chosen fields, and comments as one document;
  attachments as files.
- **Reuse:** adapter, normalizer, and tests from before commit `81c856fa`. The old search
  address `/rest/api/3/search` was removed by Atlassian. The replacement
  `/rest/api/3/search/jql` pages with `nextPageToken`; a repeated token must stop the sync with
  an error instead of looping.
- **Setup:** the Atlassian sign-in that Confluence uses, with Jira read scopes.
- **Changes:** issues by update time with a small overlap. Deleted issues are found by the full
  pass.
- **Permissions:** people who can browse the project, narrowed by the issue security level. An
  issue whose level cannot be read is `unknown`.
- **Links:** issue links, parents, Confluence pages, and GitHub pull requests. The graph already
  recognizes keys such as `ABC-123`.

### C4 Microsoft Teams

- **Content:** posts and replies of standard channels, one document per thread as in Slack.
  Files already come through SharePoint. Private chats are not supported; private and shared
  channels come later.
- **Setup:** the Microsoft sign-in, with consent per team where possible
  (`ChannelMessage.Read.Group`).
- **Changes:** the channel message delta query, which reaches back eight months. Older messages
  use the normal message list.
- **Permissions:** team members.
- **Check first:** Microsoft's sources disagree on whether these calls are still billed.

### C5 Salesforce

- **Content:** knowledge articles first, then cases, accounts, and opportunities. Admins pick
  the objects and fields; field names stay in the text so that answers can name them.
- **Setup:** an external client app with read access for one integration user.
- **Changes:** records by system modification time; deletions from the deleted-records call.
- **Permissions:** record access per person from Salesforce, and only fields that everyone with
  access to the object may read. Knowledge articles ship first because their access is simpler.
- **Limits:** a daily request budget per customer, shared with their other tools. The connector
  gets its own cap.

## 6. Packages

| Package | Content | Needs |
|---|---|---|
| C0a | Item access model, writer, policy check, record-only report | - |
| C0b | Access for the four existing connectors, account linking, enforcement flag | C0a |
| C0c | Text item types, threads, downloads outside the transaction, OAuth client per organization | C0a |
| C1 | Slack, public channels, then private channels | C0b, C0c |
| C2 | GitHub | C0b, C0c |
| C3 | Jira | C0b, C0c |
| C4 | Microsoft Teams | C1 |
| C5 | Salesforce | C0b, C0c |

Each package is one branch and one pull request, with setup texts in six languages, docs, and
migration notes. C2 and C3 can run beside C1.

## 7. Done means

- **Works:** connect, choose, sync, ask, open the citation, change, delete, revoke, and
  disconnect run as one test against recorded provider responses.
- **Private:** tests for a second organization, a person without access, a removed reader, a
  removed group member, and `unknown` access cover search, citations, graph, agents, MCP,
  exports, and cached answers.
- **Accurate:** an offline question set per connector with recorded answers, including
  questions that must not be answered.
- **Fast:** a repeat sync without changes writes no document and requests no embedding. Sync
  time and freshness are measured per connector and get a baseline before launch.
- **Recoverable:** expired sign-in, rate limit, outage, and a worker restart resume without
  duplicates or loss.
- **Simple:** an admin connects a source without reading the docs, in at most four steps.

Tests use no real accounts and no AI tokens. They cannot prove real sign-in, provider limits, or
field differences between customers, so each connector gets a trial with a test account before
it is enabled for customers.

## 8. Risks

| Risk | Answer |
|---|---|
| People lose access to files they found before | Record-only report first, then enforcement per organization |
| Emails are hidden or differ | Account linking; no match stays closed |
| Chat noise lowers answer quality | Chosen channels, start date, thread documents, quality set |
| Provider changes its API or terms | Adapter tests with recorded responses, error rate in connector health |
| Many small documents raise cost | Text hash, quiet period, per-source document limits |

## 9. Decisions (recommended option first)

1. Unknown access: closed, or open to the organization.
2. Slack: customer's own app, or a Marketplace app later.
3. Direct messages and private chats: never, or as an opt-in per person.
4. GitHub source code: off by default, or on.
5. Default history: 12 months, or everything.

## Sources

- [Torii Adoption Index](https://www.toriihq.com/research/adoption-index)
- [Slack rate limit changes](https://docs.slack.dev/changelog/2025/05/29/rate-limit-changes-for-non-marketplace-apps)
- [Atlassian: run a JQL search with the REST API](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html)
- [Microsoft Graph: chatMessage delta](https://learn.microsoft.com/en-US/graph/api/chatmessage-delta?view=graph-rest-1.0)
- [Microsoft Graph: Teams licensing](https://learn.microsoft.com/en-us/graph/teams-licenses)
