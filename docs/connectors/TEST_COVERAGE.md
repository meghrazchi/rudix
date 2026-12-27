# Tests of every connector against simulated services

This page is generated. Do not edit it; run `make connector-coverage` after a change.

`make connector-check` runs every registered connector through the real path (sign-in, encrypted
credential, setup, sync engine, ingestion) against a simulated service that is written from the
provider's API documentation. The simulation refuses every address, parameter, header, and paging
token the documentation does not know. No account, key, or network is needed. The normal backend
tests include the suite, so it also runs in CI.

- `yes`: tested, and it must pass. For changes: it arrives with the next sync.
- `yes (second)`: it arrives with the sync after the next one.
- `yes (full)`: the change arrives with the next full pass, because the service or the connector
  does not tell it earlier.
- `no [n]`: does not apply or is not covered, for the reason with that number.

In every test the token must go to the provider's own hosts only, every call must read only and
have a time limit, and no token, name, or text may be in the logs.

## Sign-in and setup

| Scenario | Box | Confluence | Dropbox | GitHub | Google Drive | HubSpot | Jira | Microsoft SharePoint / OneDrive | Microsoft Teams | Notion | Salesforce | ServiceNow | Slack | Zendesk |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Sign-in: address, scopes, state, PKCE, and code | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Disconnect gives the token back | yes | yes | yes | yes | yes | yes | yes | no [1] | no [1] | yes | yes | no [1] | yes | yes |
| A refused code makes no connection | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Sources to choose from | yes | no [2] | yes | yes | no [2] | no [2] | yes | no [2] | yes | no [2] | no [2] | no [2] | yes | no [2] |
| Expired token: refreshed once, sync goes on | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [3] | yes |
| Token about to expire: refreshed before use | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [4] | no [4] | yes | no [3] | yes |
| Access revoked: clear message, nothing lost, works after a new sign-in | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: healthy | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: revoked | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: service in trouble | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: service is busy | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## What is synced

| Scenario | Box | Confluence | Dropbox | GitHub | Google Drive | HubSpot | Jira | Microsoft SharePoint / OneDrive | Microsoft Teams | Notion | Salesforce | ServiceNow | Slack | Zendesk |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| First sync over several pages: items, texts, files, readers | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Second sync without changes: nothing written or read again | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Changed text | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| New item | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| New name | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Moved item | yes | yes (full) | yes (second) | yes | yes | no [5] | yes (full) | yes | no [6] | no [7] | yes | yes | yes | yes |
| Deleted item | yes | yes (full) | yes (second) | yes (full) | yes | yes | yes (full) | yes | yes | yes | yes | yes | yes | yes |
| Lost permission | yes (second) | no [8] | yes | yes | no [9] | yes | yes | no [9] | yes | no [8] | yes | yes | yes | yes |
| Two organizations at the same time | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Arabic, Persian, emoji, and long names | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Missing optional fields | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Unreadable, too large, and odd items | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## Interruptions

| Scenario | Box | Confluence | Dropbox | GitHub | Google Drive | HubSpot | Jira | Microsoft SharePoint / OneDrive | Microsoft Teams | Notion | Salesforce | ServiceNow | Slack | Zendesk |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Worker stopped before every page: goes on from the cursor | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| The same, with changes in between | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTTP 500 | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTTP 503 | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Timeout | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Connection refused | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Connection broken | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Answer cut off | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTML page instead of an answer | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| One short outage does not fail the run | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| 503 at every kind of call | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Rate limit at every kind of call | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Short rate limit: waited out | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [10] | yes | yes | yes |
| Long rate limit: the run is put off | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Very slow answers | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| An answer that never ends | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## Strange lists

| Scenario | Box | Confluence | Dropbox | GitHub | Google Drive | HubSpot | Jira | Microsoft SharePoint / OneDrive | Microsoft Teams | Notion | Salesforce | ServiceNow | Slack | Zendesk |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| The same page again and again | yes | yes | yes | no [11] | yes | no [12] | yes | yes | yes | yes | yes | no [13] | no [14] | yes |
| An empty page with a next page | yes | yes | yes | no [15] | yes | no [12] | yes | yes | yes | yes | yes | no [16] | no [14] | yes |
| One item on two pages | yes | yes | yes | yes | yes | no [12] | yes | yes | yes | yes | no [17] | no [13] | no [14] | yes |

## Reasons

1. The provider documents no address that takes a token back.
2. The choices are typed in, there is no list to choose from.
3. A bot token does not expire; renewing tokens is a choice of the Slack app.
4. The provider does not say when a token expires.
5. Records are in no folder.
6. A post cannot be moved to another channel.
7. A move changes only the parent, which Rudix does not show.
8. The connector does not report who may open a page.
9. The connector does not report who may open a file.
10. Salesforce has a daily allowance only; the run is put off for an hour.
11. Pages are plain numbers that the connector counts itself; it stops after 1,000 without a newer issue.
12. The connector asks for ids above the last one, so it uses no paging token.
13. The connector goes on from the last record; there is no paging token.
14. The connector asks for messages before the oldest one it has, without a paging token.
15. Pages are plain numbers that the connector counts itself.
16. Part of every test here: a page of records the account may not see.
17. Each answer names its number of rows; one with other rows is refused.

## What these tests cannot prove

- That a provider really behaves as it documents, today or after its next change.
- That the app you registered at a provider has the right settings: callback address, approved
  scopes, a review by the provider, or an administrator's consent.
- Rights and limits of a real account, plan, or region, and very large amounts of data.
- Speed: time is simulated.

The optional [live check](./LIVE_CHECK.md) answers the first three for one real account.

## Documentation the simulations follow

- Box: <https://developer.box.com/reference/get-folders-id-items>, <https://developer.box.com/reference/get-events>, <https://developer.box.com/reference/get-folders-id-collaborations>, <https://developer.box.com/reference/get-files-id-content>, <https://developer.box.com/reference/get-groups-id-memberships>, <https://developer.box.com/guides/api-calls/permissions-and-errors/rate-limits>, <https://developer.box.com/reference/get-authorize>, <https://developer.box.com/reference/post-oauth2-token--refresh>
- Confluence: <https://dac-static.atlassian.com/cloud/confluence/swagger.v3.json>, <https://developer.atlassian.com/cloud/confluence/change-notice-moderize-search-rest-apis/>, <https://developer.atlassian.com/cloud/confluence/cql-fields/>, <https://developer.atlassian.com/cloud/confluence/rate-limiting/>, <https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/>, <https://auth.atlassian.com/.well-known/openid-configuration>
- Dropbox: <https://github.com/dropbox/dropbox-api-spec/blob/main/files.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/sharing.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/users.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/auth.stone>, <https://docs.dropboxapi.com/dropbox-api/docs/oauth>
- GitHub: <https://github.com/github/rest-api-description> (api.github.com, 2022-11-28), <https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api>, <https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app>, <https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens>
- Google Drive: <https://www.googleapis.com/discovery/v1/apis/drive/v3/rest>, <https://developers.google.com/workspace/drive/api/guides/manage-changes>, <https://developers.google.com/workspace/drive/api/guides/ref-export-formats>, <https://developers.google.com/workspace/drive/api/guides/handle-errors>, <https://developers.google.com/identity/protocols/oauth2/web-server>, <https://accounts.google.com/.well-known/openid-configuration>
- HubSpot: <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Objects> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Associations> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Crm> Owners (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Properties> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/Settings/User> Provisioning (2026-09), <https://developers.hubspot.com/docs/developer-tooling/platform/usage-guidelines>, <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/Auth/Oauth> (2026-09)
- Jira: <https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json>, <https://developer.atlassian.com/cloud/jira/platform/rate-limiting/>, <https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/>, <https://auth.atlassian.com/.well-known/openid-configuration>
- Microsoft SharePoint / OneDrive: <https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-get-content-format?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-list-permissions?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/drive-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/throttling>, <https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow>, <https://learn.microsoft.com/en-us/graph/auth-v2-user>
- Microsoft Teams: <https://learn.microsoft.com/en-us/graph/api/channel-list-messages?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/chatmessage-list-replies?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/chatmessage-delta?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/team-list-members?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/organization-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/user-list-joinedteams?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/channel-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/throttling>, <https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow>, <https://learn.microsoft.com/en-us/graph/auth-v2-user>
- Notion: <https://developers.notion.com/reference/post-search>, <https://developers.notion.com/reference/search-optimizations-and-limitations>, <https://developers.notion.com/reference/get-block-children>, <https://developers.notion.com/reference/list-comments>, <https://developers.notion.com/reference/retrieve-a-page>, <https://developers.notion.com/reference/versioning>, <https://developers.notion.com/reference/request-limits>, <https://developers.notion.com/page/changelog>, <https://developers.notion.com/guides/get-started/authorization>, <https://developers.notion.com/reference/create-a-token>, <https://developers.notion.com/reference/revoke-token>
- Salesforce: <https://developer.salesforce.com/docs/platform/api-rest/guide/resources-query-more-results.html>, <https://developer.salesforce.com/docs/platform/api-rest/guide/resources-getdeleted.html>, <https://developer.salesforce.com/docs/platform/api-rest/guide/headers-api-usage.html>, <https://developer.salesforce.com/docs/platform/api-tooling/references/tooling-objects/tooling-entitydefinition.html>, <https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_twofactormethodsinfo.htm>, <https://help.salesforce.com/s/articleView?id=xcloud.remoteaccess_oauth_web_server_flow.htm&type=5>
- ServiceNow: <https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html>, <https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/inbound-REST-API-rate-limiting.html>, <https://www.servicenow.com/docs/r/servicenow-platform/knowledge-management/user-access-knowledge.html>, <https://www.servicenow.com/docs/r/zurich/platform-security/authentication/authorization-workflow.html>, <https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/r_RESTOAuthExample.html>
- Slack: <https://docs.slack.dev/reference/methods/auth.test>, <https://docs.slack.dev/reference/methods/auth.revoke>, <https://docs.slack.dev/reference/methods/conversations.history>, <https://docs.slack.dev/reference/methods/conversations.info>, <https://docs.slack.dev/reference/methods/conversations.list>, <https://docs.slack.dev/reference/methods/conversations.members>, <https://docs.slack.dev/reference/methods/conversations.replies>, <https://docs.slack.dev/reference/methods/files.info>, <https://docs.slack.dev/reference/methods/users.list>, <https://docs.slack.dev/apis/web-api/rate-limits>, <https://docs.slack.dev/reference/methods/oauth.v2.access>, <https://docs.slack.dev/authentication/installing-with-oauth>
- Zendesk: <https://developer.zendesk.com/zendesk/oas.yaml>, <https://developer.zendesk.com/api-reference/help_center/help-center-api/articles/>, <https://developer.zendesk.com/api-reference/help_center/help-center-api/user_segments/>, <https://developer.zendesk.com/api-reference/introduction/rate-limits/>, <https://developer.zendesk.com/api-reference/ticketing/oauth/grant_type_tokens/>, <https://support.zendesk.com/hc/en-us/articles/4408845965210>
