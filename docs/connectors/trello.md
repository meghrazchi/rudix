# Trello Connector

Read-only sync of the cards of chosen Trello boards. Provider key: `trello`.

## What is synced

- One text document (`record`) per open card: name, board, list, labels, due date, description,
  checklists with their ticks, and comments with the display name of their authors (the newest
  1,000 per card).
- One `attachment` per uploaded file of a card that has an allowed type and size.

Not synced: archived cards, cards of archived lists, closed boards, linked attachments (only
uploads), custom fields, members assigned to a card, stickers, covers, and activity other than
comments.

## Setup at Trello

1. Open [the apps page](https://trello.com/apps/admin), create a Power-Up in your Workspace, and
   generate its **API key**. You do not need to add the Power-Up to a board.
2. Open this address with your key, and allow access:
   `https://trello.com/1/authorize?expiration=never&scope=read&response_type=token&name=Rudix&key=YOUR_API_KEY`
3. Enter the API key and the token in Rudix, then choose the boards.

The token reads what its account can open. Use an account that can open every board to sync. It
stops working when the account revokes it in its Trello settings.

### Why a key and token, not OAuth 2.0

Trello added OAuth 2.0 (3LO) in September 2026 and keeps API tokens. Atlassian recommends API
tokens for unattended server integrations, and the download of an uploaded file is documented only
with the key and token header. Both are sent in the `Authorization` header, never in an address.

## Scopes

`read` only. Not `write`, not `account` (which would read email addresses). Rudix sends only GET
requests. It cannot check which scopes a token has, so make it with the address above.

## Settings

| Setting | Meaning |
|---|---|
| `board_ids` | The boards, all of one Workspace |
| `include_comments` | Default on (advanced) |
| `include_attachments` | Default on (advanced) |
| `file_types` | Default pdf, docx, txt, md (advanced) |
| `max_file_size_mb` | Default 10, at most 250 (advanced) |

One connection reads one Workspace: that of the first chosen board (by id). Cards of chosen boards
in another Workspace are synced but stay closed (`unknown`). Connect a second source for them.

## Access

| Board visibility | Who finds its cards in Rudix |
|---|---|
| Private | The members of the board, observers and guests of it included |
| Workspace | The board members and the full members of the Workspace |
| Enterprise (organization) | The same as Workspace, which is narrower than Trello |
| Public | Everybody (`public`) |
| Anything else, or members not readable | Nobody (`unknown`) |

- Deactivated and not yet confirmed members are left out.
- Workspace admins who open private boards only through a paid plan are not included.
- Trello gives no email addresses of other members, so nobody is matched by email. Linking an
  own account is not offered: this connector uses a key and token instead of an OAuth sign-in, and a
  typed token is not accepted as proof. Closed boards are open to owners and admins of the
  organization only, unless an admin opens the source for everybody.
- Workspace members are read again after each sync, board members with each sync of the cards.
- The text and the files of a card are downloaded with the readers of that moment.

## Sync and deletions

Trello has no list of changes that names every edit, so every run reads all cards. Unchanged cards
are not embedded again.

- New and edited cards, new files, and board membership changes arrive with the next sync.
- Removed cards (deleted, archived, moved away) arrive with the next full pass, which is at the
  latest the run after next. The engine holds back mass deletions until a second pass agrees.
- A chosen board that is deleted, archived, or no longer open to the account of the token leaves
  with its cards, and the other boards go on. When none of the chosen boards can be opened, the
  sync stops with a message and nothing is removed.

## Limits

Trello allows 100 requests per 10 seconds per token and 300 per key. A run needs about one request
per card, one more per card with comments, and a few per 20 cards, so 5,000 commented cards take at
least nine minutes. A 429 answer waits 10 seconds. A board's card ids are read 1,000 at a time.
A redirect of a file is followed only to `trello.com` and `trellousercontent.com`, and the token is
never sent to the latter.

## What the tests cannot prove

The tests use handwritten answers and a simulated service. Check with a real account before
release:

- that uploaded files download with the header, and which host a redirect names (another host is
  refused, and the file is then left out);
- the answers for a revoked token and for a closed board (Trello uses 401 for both);
- the permission level names, and that Workspace memberships list no guests;
- boards with more than 1,000 open cards: the order of Trello's card list with `before` is not
  documented.

## Terms

The [Atlassian Developer Terms](https://developer.atlassian.com/platform/marketplace/atlassian-developer-terms/)
as read on 2026-12-27 name no ban on indexing or AI use of a customer's own content. They link to
further terms for Trello; have them read before offering the connector.

## Sources

Checked on 2026-12-27:
[authorization](https://developer.atlassian.com/cloud/trello/guides/rest-api/authorization/),
[OAuth 2.0 announcement](https://community.developer.atlassian.com/t/oauth-2-0-3lo-is-now-available-for-trello/102691),
[rate limits](https://developer.atlassian.com/cloud/trello/guides/rest-api/rate-limits/),
[nested resources](https://developer.atlassian.com/cloud/trello/guides/rest-api/nested-resources/),
[object definitions](https://developer.atlassian.com/cloud/trello/guides/rest-api/object-definitions/),
[cards](https://developer.atlassian.com/cloud/trello/rest/api-group-cards/),
[boards](https://developer.atlassian.com/cloud/trello/rest/api-group-boards/),
[organizations](https://developer.atlassian.com/cloud/trello/rest/api-group-organizations/),
[board visibility](https://support.atlassian.com/trello/docs/changing-the-visibility-of-a-board/),
[attachment download](https://community.developer.atlassian.com/t/update-authenticated-access-to-s3/43681).
