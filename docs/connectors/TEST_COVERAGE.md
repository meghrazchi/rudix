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

| Scenario | Amazon S3 | Asana | Azure DevOps | Box | Confluence | DocuSign | Dropbox | Figma | GitHub | GitLab | Google Cloud Storage | Google Drive | HubSpot | Jira | Linear | Microsoft SharePoint / OneDrive | Microsoft Teams | monday.com | Notion | Salesforce | ServiceNow | Slack | Zendesk | Zoom |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Sign-in: address, scopes, state, PKCE, and code, or a key | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Disconnect gives the token back | no [1] | yes | no [1] | yes | yes | no [1] | yes | no [2] | yes | yes | yes | yes | yes | yes | yes | no [1] | no [1] | yes | yes | yes | no [1] | yes | yes | yes |
| A refused code or key makes no connection | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Sources to choose from | no [3] | yes | yes | yes | no [3] | no [3] | yes | yes | yes | yes | yes | no [3] | no [3] | yes | yes | no [3] | yes | yes | no [3] | no [3] | no [3] | yes | no [3] | no [3] |
| Expired token: refreshed once, sync goes on | no [4] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [5] | yes | yes |
| Token about to expire: refreshed before use | no [4] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [6] | no [6] | yes | no [5] | yes | yes |
| Access revoked: clear message, nothing lost, works after a new sign-in | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: healthy | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: revoked | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: service in trouble | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Check connection: service is busy | no [7] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## What is synced

| Scenario | Amazon S3 | Asana | Azure DevOps | Box | Confluence | DocuSign | Dropbox | Figma | GitHub | GitLab | Google Cloud Storage | Google Drive | HubSpot | Jira | Linear | Microsoft SharePoint / OneDrive | Microsoft Teams | monday.com | Notion | Salesforce | ServiceNow | Slack | Zendesk | Zoom |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| First sync over several pages: items, texts, files, readers | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Second sync without changes: nothing written or read again | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Changed text | yes | yes | yes | yes | yes | no [8] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| New item | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| New name | yes (second) | yes | yes | yes | yes | no [9] | yes | yes | yes | yes | yes (second) | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Moved item | yes (second) | yes | yes | yes | yes (full) | no [10] | yes (second) | yes | yes | yes | yes (second) | yes | no [11] | yes (full) | yes | yes | no [12] | yes | no [13] | yes | yes | yes | yes | no [14] |
| Deleted item | yes (second) | yes (full) | yes | yes | yes (full) | yes (full) | yes (second) | yes | yes (full) | yes (full) | yes (second) | yes | yes | yes (full) | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Lost permission | no [15] | yes | yes | yes (second) | no [16] | no [17] | yes | yes | yes | yes | no [18] | no [19] | yes | yes | yes (second) | no [19] | yes | yes | no [16] | yes | yes | yes | yes | yes |
| Closed to some readers between the listing and the download | no [20] | yes | no [20] | no [20] | no [20] | no [20] | no [20] | no [20] | yes | yes | no [20] | no [20] | no [20] | yes | yes | no [20] | no [20] | no [20] | no [20] | no [20] | no [20] | no [20] | no [20] | no [20] |
| Two organizations at the same time | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Arabic, Persian, emoji, and long names | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Missing optional fields | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Unreadable, too large, and odd items | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## Interruptions

| Scenario | Amazon S3 | Asana | Azure DevOps | Box | Confluence | DocuSign | Dropbox | Figma | GitHub | GitLab | Google Cloud Storage | Google Drive | HubSpot | Jira | Linear | Microsoft SharePoint / OneDrive | Microsoft Teams | monday.com | Notion | Salesforce | ServiceNow | Slack | Zendesk | Zoom |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Worker stopped before every page: goes on from the cursor | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| The same, with changes in between | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTTP 500 | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTTP 503 | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Timeout | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Connection refused | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Connection broken | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Answer cut off | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| HTML page instead of an answer | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| One short outage does not fail the run | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| 503 at every kind of call | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Rate limit at every kind of call | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Short rate limit: waited out | no [7] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | no [21] | yes | yes | yes | yes |
| Long rate limit: the run is put off | no [7] | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Very slow answers | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| An answer that never ends | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

## Strange lists

| Scenario | Amazon S3 | Asana | Azure DevOps | Box | Confluence | DocuSign | Dropbox | Figma | GitHub | GitLab | Google Cloud Storage | Google Drive | HubSpot | Jira | Linear | Microsoft SharePoint / OneDrive | Microsoft Teams | monday.com | Notion | Salesforce | ServiceNow | Slack | Zendesk | Zoom |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| The same page again and again | yes | yes | no [22] | yes | yes | yes | yes | no [23] | no [24] | yes | yes | yes | no [25] | yes | yes | yes | yes | yes | yes | yes | no [26] | no [27] | yes | yes |
| An empty page with a next page | yes | yes | no [22] | yes | yes | no [28] | yes | no [23] | no [29] | yes | yes | yes | no [25] | yes | yes | yes | yes | yes | yes | yes | no [30] | no [27] | yes | yes |
| One item on two pages | yes | yes | no [22] | yes | yes | no [31] | yes | no [23] | yes | yes | yes | yes | no [25] | yes | yes | yes | yes | yes | yes | no [32] | no [26] | no [27] | yes | yes |

## Reasons

1. The provider documents no address that takes a token back.
2. Figma documents no call that gives a token back.
3. The choices are typed in, there is no list to choose from.
4. An access key does not expire and has no refresh.
5. A bot token does not expire; renewing tokens is a choice of the Slack app.
6. The provider does not say when a token expires.
7. S3 answers 503 Slow Down without a time, so the connector always waits a minute.
8. A completed envelope cannot be changed, and only completed ones are synced.
9. The subject of a completed envelope cannot be changed.
10. Folders are personal and are not synced.
11. Records are in no folder.
12. A post cannot be moved to another channel.
13. A move changes only the parent, which Rudix does not show.
14. A Zoom recording is in no folder; it belongs to the host of its meeting.
15. S3 does not say which people may read a file; every item stays closed.
16. The connector does not report who may open a page.
17. The recipients of a completed envelope cannot be changed.
18. The connector does not know who may open a file; every file stays closed.
19. The connector does not report who may open a file.
20. The connector does not ask for the readers again when it reads the text, so a restriction in that moment arrives with a later sync.
21. Salesforce has a daily allowance only; the run is put off for an hour.
22. A query has no pages: the connector asks for the numbers above the last one.
23. Figma sends each list in one answer, there are no pages.
24. Pages are plain numbers that the connector counts itself; it stops after 1,000 without a newer issue.
25. The connector asks for ids above the last one, so it uses no paging token.
26. The connector goes on from the last record; there is no paging token.
27. The connector asks for messages before the oldest one it has, without a paging token.
28. Pages are positions in the list, so an empty one is an error.
29. Pages are plain numbers that the connector counts itself.
30. Part of every test here: a page of records the account may not see.
31. Pages are positions in the list.
32. Each answer names its number of rows; one with other rows is refused.

## What these tests cannot prove

- That a provider really behaves as it documents, today or after its next change.
- That the app you registered at a provider has the right settings: callback address, approved
  scopes, a review by the provider, or an administrator's consent.
- Rights and limits of a real account, plan, or region, and very large amounts of data.
- Speed: time is simulated.

The optional [live check](./LIVE_CHECK.md) answers the first three for one real account.

## Documentation the simulations follow

- Amazon S3: <https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectsV2.html>, <https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html>, <https://docs.aws.amazon.com/AmazonS3/latest/API/API_Object.html>, <https://docs.aws.amazon.com/AmazonS3/latest/API/API_Error.html>, <https://docs.aws.amazon.com/general/latest/gr/s3.html>, <https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html>, <https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html>
- Asana: <https://github.com/Asana/openapi/blob/master/defs/asana_oas.yaml>, <https://developers.asana.com/docs/pagination>, <https://developers.asana.com/docs/rate-limits>, <https://developers.asana.com/docs/errors>, <https://developers.asana.com/docs/oauth-scopes>, <https://developers.asana.com/docs/oauth>
- Azure DevOps: <https://learn.microsoft.com/en-us/rest/api/azure/devops/?view=azure-devops-rest-7.1>, <https://learn.microsoft.com/en-us/azure/devops/integrate/concepts/rate-limits>, <https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/entra-oauth>, <https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow>, <https://learn.microsoft.com/en-us/graph/auth-v2-user>
- Box: <https://developer.box.com/reference/get-folders-id-items>, <https://developer.box.com/reference/get-events>, <https://developer.box.com/reference/get-folders-id-collaborations>, <https://developer.box.com/reference/get-files-id-content>, <https://developer.box.com/reference/get-groups-id-memberships>, <https://developer.box.com/guides/api-calls/permissions-and-errors/rate-limits>, <https://developer.box.com/reference/get-authorize>, <https://developer.box.com/reference/post-oauth2-token--refresh>
- Confluence: <https://dac-static.atlassian.com/cloud/confluence/swagger.v3.json>, <https://developer.atlassian.com/cloud/confluence/change-notice-moderize-search-rest-apis/>, <https://developer.atlassian.com/cloud/confluence/cql-fields/>, <https://developer.atlassian.com/cloud/confluence/rate-limiting/>, <https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/>, <https://auth.atlassian.com/.well-known/openid-configuration>
- DocuSign: <https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/envelopes/liststatuschanges/>, <https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/enveloperecipients/list/>, <https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/envelopedocuments/get/>, <https://developers.docusign.com/platform/auth/reference/user-info/>, <https://developers.docusign.com/platform/resource-limits/>, <https://github.com/docusign/OpenAPI-Specifications>, <https://developers.docusign.com/platform/auth/confidential-authcode-get-token/>, <https://developers.docusign.com/platform/auth/reference/scopes/>
- Dropbox: <https://github.com/dropbox/dropbox-api-spec/blob/main/files.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/sharing.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/users.stone>, <https://github.com/dropbox/dropbox-api-spec/blob/main/auth.stone>, <https://docs.dropboxapi.com/dropbox-api/docs/oauth>
- Figma: <https://developers.figma.com/docs/rest-api/folders-endpoints/>, <https://developers.figma.com/docs/rest-api/file-endpoints/>, <https://developers.figma.com/docs/rest-api/file-node-types/>, <https://developers.figma.com/docs/rest-api/comments-endpoints/>, <https://developers.figma.com/docs/rest-api/rate-limits/>, <https://developers.figma.com/docs/rest-api/errors/>, <https://github.com/figma/rest-api-spec>, <https://developers.figma.com/docs/rest-api/oauth-apps/>, <https://developers.figma.com/docs/rest-api/scopes/>, <https://developers.figma.com/docs/rest-api/changelog/>
- GitHub: <https://github.com/github/rest-api-description> (api.github.com, 2022-11-28), <https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api>, <https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app>, <https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens>
- GitLab: <https://docs.gitlab.com/api/rest/#pagination>, <https://docs.gitlab.com/api/projects/>, <https://docs.gitlab.com/api/repositories/#list-all-repository-trees-in-a-project>, <https://docs.gitlab.com/api/repository_files/#retrieve-a-raw-file-from-a-repository>, <https://docs.gitlab.com/api/branches/#retrieve-a-repository-branch>, <https://docs.gitlab.com/api/issues/#list-all-project-issues>, <https://docs.gitlab.com/api/merge_requests/#list-project-merge-requests>, <https://docs.gitlab.com/api/notes/>, <https://docs.gitlab.com/api/wikis/>, <https://docs.gitlab.com/api/project_members/#list-all-members-of-a-project>, <https://docs.gitlab.com/user/permissions/>, <https://docs.gitlab.com/user/gitlab_com/rate_limits/>, <https://docs.gitlab.com/api/oauth2/>, <https://docs.gitlab.com/integration/oauth_provider/#view-all-authorized-applications>
- Google Cloud Storage: <https://docs.cloud.google.com/storage/docs/json_api/v1/objects>, <https://docs.cloud.google.com/storage/docs/json_api/v1/objects/list>, <https://docs.cloud.google.com/storage/docs/json_api/v1/objects/get>, <https://docs.cloud.google.com/storage/docs/json_api/v1/buckets/list>, <https://docs.cloud.google.com/storage/docs/json_api/v1/status-codes>, <https://docs.cloud.google.com/storage/docs/request-endpoints>, <https://docs.cloud.google.com/storage/docs/objects>, <https://developers.google.com/identity/protocols/oauth2/web-server>, <https://docs.cloud.google.com/storage/docs/oauth-scopes>
- Google Drive: <https://www.googleapis.com/discovery/v1/apis/drive/v3/rest>, <https://developers.google.com/workspace/drive/api/guides/manage-changes>, <https://developers.google.com/workspace/drive/api/guides/ref-export-formats>, <https://developers.google.com/workspace/drive/api/guides/handle-errors>, <https://developers.google.com/identity/protocols/oauth2/web-server>, <https://accounts.google.com/.well-known/openid-configuration>
- HubSpot: <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Objects> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Associations> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Crm> Owners (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/CRM/Properties> (2026-09), <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/Settings/User> Provisioning (2026-09), <https://developers.hubspot.com/docs/developer-tooling/platform/usage-guidelines>, <https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/Auth/Oauth> (2026-09)
- Jira: <https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json>, <https://developer.atlassian.com/cloud/jira/platform/rate-limiting/>, <https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/>, <https://auth.atlassian.com/.well-known/openid-configuration>
- Linear: <https://linear.app/developers/graphql>, <https://linear.app/developers/pagination>, <https://linear.app/developers/filtering>, <https://linear.app/developers/rate-limiting>, <https://github.com/linear/linear/blob/master/packages/sdk/src/schema.graphql>, <https://linear.app/docs/private-teams>, <https://linear.app/docs/members-roles>, <https://linear.app/docs/delete-archive-issues>, <https://linear.app/developers/oauth-2-0-authentication>
- Microsoft SharePoint / OneDrive: <https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-get-content-format?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/driveitem-list-permissions?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/drive-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/throttling>, <https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow>, <https://learn.microsoft.com/en-us/graph/auth-v2-user>
- Microsoft Teams: <https://learn.microsoft.com/en-us/graph/api/channel-list-messages?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/chatmessage-list-replies?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/chatmessage-delta?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/team-list-members?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/organization-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/user-list-joinedteams?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/api/channel-list?view=graph-rest-1.0>, <https://learn.microsoft.com/en-us/graph/throttling>, <https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow>, <https://learn.microsoft.com/en-us/graph/auth-v2-user>
- monday.com: <https://developer.monday.com/api-reference/docs/rate-limits>, <https://developer.monday.com/api-reference/docs/error-handling>, <https://developer.monday.com/api-reference/docs/api-versioning>, <https://developer.monday.com/api-reference/reference/boards>, <https://developer.monday.com/api-reference/reference/items>, <https://developer.monday.com/api-reference/reference/items-page>, <https://developer.monday.com/api-reference/reference/next-items-page>, <https://developer.monday.com/api-reference/reference/column-values-v2>, <https://developer.monday.com/api-reference/reference/updates>, <https://developer.monday.com/api-reference/reference/replies>, <https://developer.monday.com/api-reference/reference/docs>, <https://developer.monday.com/api-reference/reference/export-markdown-from-doc>, <https://developer.monday.com/api-reference/reference/assets-1>, <https://developer.monday.com/api-reference/reference/users>, <https://developer.monday.com/api-reference/reference/teams>, <https://developer.monday.com/api-reference/reference/workspaces>, <https://developer.monday.com/api-reference/reference/activity-logs>, <https://developer.monday.com/api-reference/reference/account>, <https://developer.monday.com/api-reference/reference/me>, <https://developer.monday.com/apps/docs/oauth-2-1>
- Notion: <https://developers.notion.com/reference/post-search>, <https://developers.notion.com/reference/search-optimizations-and-limitations>, <https://developers.notion.com/reference/get-block-children>, <https://developers.notion.com/reference/list-comments>, <https://developers.notion.com/reference/retrieve-a-page>, <https://developers.notion.com/reference/versioning>, <https://developers.notion.com/reference/request-limits>, <https://developers.notion.com/page/changelog>, <https://developers.notion.com/guides/get-started/authorization>, <https://developers.notion.com/reference/create-a-token>, <https://developers.notion.com/reference/revoke-token>
- Salesforce: <https://developer.salesforce.com/docs/platform/api-rest/guide/resources-query-more-results.html>, <https://developer.salesforce.com/docs/platform/api-rest/guide/resources-getdeleted.html>, <https://developer.salesforce.com/docs/platform/api-rest/guide/headers-api-usage.html>, <https://developer.salesforce.com/docs/platform/api-tooling/references/tooling-objects/tooling-entitydefinition.html>, <https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_twofactormethodsinfo.htm>, <https://help.salesforce.com/s/articleView?id=xcloud.remoteaccess_oauth_web_server_flow.htm&type=5>
- ServiceNow: <https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html>, <https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/inbound-REST-API-rate-limiting.html>, <https://www.servicenow.com/docs/r/servicenow-platform/knowledge-management/user-access-knowledge.html>, <https://www.servicenow.com/docs/r/zurich/platform-security/authentication/authorization-workflow.html>, <https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/r_RESTOAuthExample.html>
- Slack: <https://docs.slack.dev/reference/methods/auth.test>, <https://docs.slack.dev/reference/methods/auth.revoke>, <https://docs.slack.dev/reference/methods/conversations.history>, <https://docs.slack.dev/reference/methods/conversations.info>, <https://docs.slack.dev/reference/methods/conversations.list>, <https://docs.slack.dev/reference/methods/conversations.members>, <https://docs.slack.dev/reference/methods/conversations.replies>, <https://docs.slack.dev/reference/methods/files.info>, <https://docs.slack.dev/reference/methods/users.list>, <https://docs.slack.dev/apis/web-api/rate-limits>, <https://docs.slack.dev/reference/methods/oauth.v2.access>, <https://docs.slack.dev/authentication/installing-with-oauth>
- Zendesk: <https://developer.zendesk.com/zendesk/oas.yaml>, <https://developer.zendesk.com/api-reference/help_center/help-center-api/articles/>, <https://developer.zendesk.com/api-reference/help_center/help-center-api/user_segments/>, <https://developer.zendesk.com/api-reference/introduction/rate-limits/>, <https://developer.zendesk.com/api-reference/ticketing/oauth/grant_type_tokens/>, <https://support.zendesk.com/hc/en-us/articles/4408845965210>
- Zoom: <https://developers.zoom.us/docs/api/meetings/#tag/cloud-recording/get/users/{userId}/recordings>, <https://developers.zoom.us/docs/api/meetings/#tag/cloud-recording/get/meetings/{meetingId}/recordings>, <https://developers.zoom.us/docs/api/users/#tag/users/get/users/{userId}>, <https://developers.zoom.us/docs/api/using-zoom-apis/>, <https://developers.zoom.us/docs/api/pagination/>, <https://developers.zoom.us/docs/api/rate-limits/>, <https://developers.zoom.us/docs/api/errors/>, <https://developers.zoom.us/docs/integrations/oauth/>, <https://developers.zoom.us/docs/integrations/oauth-scopes-overview/>
