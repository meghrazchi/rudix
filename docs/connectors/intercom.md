# Intercom connector

Provider key `intercom`. Read only: `GET` requests, and `POST` only for the conversation search.

## What is synced

| Intercom | Rudix item | Text | Default |
|---|---|---|---|
| Help center article (published) | `wiki_page` `article:<id>` | Title, description, body | on |
| Internal article (published) | `wiki_page` `internal:<id>` | Title, body | on |
| Closed conversation | `thread` `conversation:<id>` | Title, first message, answers | **off** |

Not synced: drafts, images and attachments, languages other than the default one of an article,
snippets, external pages, tickets, internal notes, open and snoozed conversations.

**Conversations are off by default** because they contain personal data of the customer's own
customers. When switched on, customers appear as "Customer": their name, email, and IP address are
not copied. What they wrote stays as it is and can contain personal data. Teammates appear by name.
Notes are not requested. A comment that a teammate wrote while assigning a conversation is included.

## How changes are found

- Intercom has no change list for articles, so every run lists
  [help center articles](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/articles/listarticles)
  and [internal articles](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/internal-articles/listinternalarticles).
  Unchanged ones are neither downloaded nor embedded again.
- The list of internal articles does not say whether one is published. The connector asks the
  [content search](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/content/searchcontent)
  for the published ones and takes only those.
- Lists are paged by number, so an entry can slip through while others change. An article that is
  missing is read by id before it is removed. When more than 50 are missing, or at least 20 and half of all,
  a full pass follows, which has its own protection against mass deletion.
- Conversations: [search](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/conversations/searchconversations)
  by update time with a 15 minute overlap, plus the
  [deleted ones](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/conversations/listdeletedconversationids).
  A conversation that is opened again leaves until it is closed.
- Conversations that get older than the chosen history leave with the next full pass.

## Setup at Intercom

1. Open the [Developer Hub](https://app.intercom.com/a/apps/_/developer-hub), create an app, and on
   its Authentication page switch on
   [OAuth](https://developers.intercom.com/docs/build-an-integration/learn-more/authentication/setting-up-oauth)
   with the Rudix redirect URL.
2. Tick only the permissions below. Intercom takes them from the app, not from the sign-in
   address, so Rudix cannot ask for them and shows none in its setup guide.
3. Put the client id and secret from Basic Information into `CONNECTOR_OAUTH_CLIENTS` for `intercom`.
4. An app that other workspaces connect to needs Intercom's review.
5. When connecting, choose the address the browser shows in Intercom, then sign in.

| Permission in the Developer Hub | API name | Why |
|---|---|---|
| Read and list articles | `read_articles_scope` | Both kinds of articles, help centers |
| Read content data | `read_content` | Which internal articles are published |
| Read admins | `read_admins` | Who the teammates are |
| Read conversations | `read_conversations` | Only when conversations are switched on |

See the [list of permissions](https://developers.intercom.com/docs/build-an-integration/learn-more/authentication/oauth-scopes).

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `workspace_address` | asked at connect | `app.intercom.com`, `app.eu.intercom.com`, or `app.au.intercom.com` |
| `include_articles` | on | Help center articles |
| `include_internal_articles` | on | Internal articles |
| `include_conversations` | off | Closed conversations with customers |
| `history_months` | 12 | Conversations updated in this span (30-day months) |

The address decides the API host: `api.intercom.io`, `api.eu.intercom.io`, or `api.au.intercom.io`.
No other host ever gets the token, except that sign-in and disconnect use `api.intercom.io` for all
regions, as documented. A workspace of another region than the chosen one is refused. A token
belongs to one workspace; after signing in to another one, the next run is a full pass.

Every request names API version `2.19` (`Intercom-Version`).

## Access

Customers, leads, and visitors are never readers.

| Item | Access |
|---|---|
| Article for `everyone`, in a help center that is switched on | `public_in_source` |
| Article for `everyone`, help center switched off or not recognized by its address | group `teammates` |
| Article limited to users, leads, visitors, or a custom audience | group `teammates` |
| Article without an audience, or with one we do not know | `unknown` (closed) |
| Internal article | group `teammates` |
| Conversation with an assigned teammate | that teammate only |
| Conversation without one | `unknown` (closed) |

- `teammates` is everybody in the [list of admins](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/admins/listadmins).
  Intercom says that [all teammates can view Knowledge content](https://www.intercom.com/help/en/articles/9357957-knowledge-hub-faqs).
  Its [permission page](https://www.intercom.com/help/en/articles/176-teammate-permissions-how-to-control-workspace-access)
  also names a level "Can view content" without saying whether it can be taken away. If it can, the API does not
  show it, and such a teammate would still count as a reader.
- Which other teammates may open a conversation is a setting of each teammate that the API does not
  show. The assigned one [can always open it](https://www.intercom.com/help/en/articles/176-teammate-permissions-how-to-control-workspace-access).
- Emails: Intercom says only for the connected teammate whether the address is verified, and
  [warns about unverified ones](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/admins/identifyadmin).
  So only that one is used. Other teammates find nothing that is
  closed, unless an admin of Rudix opens the source for everybody.
- Linking an own account is not offered. Intercom ties the permission of an app to the workspace, and
  [giving a token back uninstalls the app](https://developers.intercom.com/docs/build-an-integration/learn-more/authentication/installing-uninstalling-apps)
  there, so the sign-in of one teammate could end the connection.
- The audience and the assigned teammate are read again with each text of an article or conversation. A changed audience
  arrives with the next run.

## Limits

- [Rate limits](https://developers.intercom.com/docs/references/rest-api/errors/rate-limiting):
  10,000 calls a minute per app, given out in windows of ten seconds. A 429 waits until
  `X-RateLimit-Reset`, or ten seconds when it is absent.
- 20,000 articles of both kinds, 10,000 published internal articles (the end of the content search);
  with more, the run fails and says so.
- The latest 500 messages of a conversation, 1,000,000 characters per item, 20 MB per answer.
- Only conversations that the connected teammate may open are synced.
- A conversation or article whose answer is refused or too large does not stop the run. It keeps
  the text of its last sync until it can be read again.

## Disconnecting

Rudix calls [`POST /auth/uninstall`](https://developers.intercom.com/docs/build-an-integration/learn-more/authentication/installing-uninstalling-apps)
with the token. This uninstalls the app from the workspace, so a second connection of the same app
to the same workspace probably stops working too and has to sign in again.

## Terms

Read the [Developer Terms](https://developers.intercom.com/docs/publish-to-the-app-store/intercom-developer-terms)
before offering this connector to customers:

- 3.2.1(g) forbids copies of data obtained through Intercom except as needed for the intended
  feature of the app and with the express consent of the end users. An index is such a copy.
- 3.2(e) forbids building products similar to or competing with Intercom. Intercom sells AI answers
  from help content (Fin, Copilot).
- 3.2(i) forbids that anybody but the person who received a token uses the app to reach that person's
  data. One administrator's token serving a whole organization needs a legal opinion.

We found no clause that forbids AI use as such.

## What the tests cannot prove

The tests use handwritten answers and no network. Not verified against a live workspace:

- that the ids of the content search are those of the internal articles, and how fast the search
  notices that one was published or taken back. One that is taken back between listing and
  download is still stored, for teammates, until the next run;
- that the body of a published article with unpublished changes is the published one;
- that the address of an article starts with that of its help center;
- that the help center audience is always filled; an article without it stays closed;
- that sign-in accepts the usual extra parameters (`response_type`, `grant_type`, `redirect_uri`);
- how an old search cursor is answered (assumed 400; the search then starts again);
- the links to internal articles, for which Intercom documents no address: they open Knowledge.
