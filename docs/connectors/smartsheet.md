# Smartsheet connector

Read-only. Reads the chosen sheets, and every sheet of the chosen workspaces (folders included).

## What is synced

- **The sheet**: its column names and the discussions about the whole sheet.
- **Rows**, in groups: each row with column names and the values the sheet shows (formulas give
  their result, links keep their address), the name of the row it is indented under, and its
  discussions. Groups are built from row ids, so sorting or moving rows changes nothing and a new
  or deleted row changes one group. Empty rows are left out.
- **Attached files** of the sheet, its rows, and its comments: pdf, docx, txt, md, csv, json.
- Not synced: reports, dashboards, links attached as files (also Drive, Box, and OneDrive links),
  proofs metadata, cell history, forms, Sheets outside the chosen workspaces unless chosen.

## Setup

1. In the Smartsheet developer tools of your region (<https://developers.smartsheet.com/register>),
   create an app with the redirect address Rudix shows. Give the client id and secret to the
   operator (`CONNECTOR_OAUTH_CLIENTS`, provider `smartsheet`).
2. Connect, choose the data region (`com`, `eu`, `au`), sign in, and pick sheets or workspaces.

The signed-in account needs to see every chosen sheet; a dedicated account is recommended.
Smartsheet Gov is not supported.

| Setting | Default | Meaning |
|---|---|---|
| Sheets and workspaces | (choose) | What to sync |
| Data region | com | Host: `api.smartsheet.com`, `.eu`, or `.au` (fixed list) |
| Include discussions | on | Comments in the text |
| Include attached files | on | Files |
| Largest file size (MB) | 20 | Larger files are left out |

## Scopes

- `READ_SHEETS`: sheets, rows, discussions, attachments.
- `READ_USERS`: the members of groups a sheet is shared with.

Smartsheet's reference does not name the scope of the shares and workspace calls. If Smartsheet
asks for another one (error 4008), the run fails with "lacks a scope"; no write scope is asked
for without a check.

## Who finds what

The readers of everything in a sheet are the people and groups the sheet is shared with, plus
those its workspace is shared with (`GET /shares`, once plain and once with
`sharingInclude=WORKSPACE`). If Smartsheet leaves the workspace shares out, those people do not
find the content (too little, never too much).

- Nothing is ever public. **Published sheets** add no readers: a published address is not a share.
- People outside your account are readers when the sheet is shared with their address.
- People are matched by the address Smartsheet shows. Its documentation does not say whether the
  address was verified. It names one for every reader, so linking an own account is not offered.
- Groups are read with their members; a deleted group has none.
- Shares that cannot be read: the sheet is `unknown`, so nobody finds it.
- A change of shares arrives with the next sync.

## How changes are found

Smartsheet has no change feed that covers rows, comments, files, and shares. Every sync therefore
reads every chosen sheet; only changed text is downloaded and embedded again. Per sheet this is
about: rows (one call per 1000), discussions and attachments (one per 100), two or more share
calls. The limit is 300 calls per minute per token; after error 4003 the run waits 60 seconds.
Removing many items at once asks for a full pass, which holds back mass deletions.

A large sheet comes in several pages that share one read. Rows that change between two pages arrive
with the next sync at the latest. Sheets and workspaces that were deleted or closed to the account are
left out and their items leave at the end of the sync. When none of the chosen ones can be opened, the
sync stops with a message and nothing is removed; a workspace that opens and is empty is fine.

## Limits

- At most 500 chosen sources and 500 folders; a sheet of up to 50,000 rows.
- Above 50,000 synced items, deletions are only found by full passes.
- EU and AU accounts are separate Smartsheet instances: the app has to be registered in that
  region, and one deployment holds one client per provider.

## What the tests cannot prove

All tests run against a simulated service written from the documentation.

- That `READ_SHEETS` is enough for the shares and workspace calls.
- That `sharingInclude=WORKSPACE` behaves as documented (the community reports cases where it has
  no effect).
- The sign-in of the EU and AU regions: the documentation only names the `.com` addresses.
- The host of the temporary file address (accepted: `amazonaws.com` and Smartsheet hosts, without
  the token).
- Real response sizes, paging fields such as `totalRowCount`, and limits of large accounts.

## Terms

The [Developer Program Agreement](https://www.smartsheet.com/legal/developer-program-agreement)
lets an app process end user content only as the user authorizes (5.2) and names no rule on
indexing or AI. Giving an app to other customers may need Smartsheet's written approval: have this
checked before offering the connector.

## Sources

- <https://developers.smartsheet.com/api/smartsheet/guides/advanced-topics/oauth>
- <https://developers.smartsheet.com/api/smartsheet/openapi/tokens/tokens-getorrefresh>
- <https://developers.smartsheet.com/api/smartsheet/guides/basics/base-url>
- <https://developers.smartsheet.com/api/smartsheet/guides/advanced-topics/scalability-options>
- <https://developers.smartsheet.com/api/smartsheet/changelog>
- <https://developers.smartsheet.com/api/smartsheet/openapi/sheets/getsheet>
- <https://developers.smartsheet.com/api/smartsheet/openapi/sharing/list-asset-shares>
- <https://developers.smartsheet.com/api/smartsheet/openapi/workspaces/get-workspace-children>
- <https://developers.smartsheet.com/api/smartsheet/openapi/folders/get-folder-children>
- <https://developers.smartsheet.com/api/smartsheet/openapi/discussions/discussions-list>
- <https://developers.smartsheet.com/api/smartsheet/openapi/attachments/attachments-get>
- <https://developers.smartsheet.com/api/smartsheet/openapi/groups/get-group>
