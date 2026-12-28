# Front

Read-only connector for Front (front.com) knowledge base articles and, when chosen, conversations
of shared inboxes. Provider key `front`, package
`backend/app/domains/connectors/providers/front/`.

## What is synced

- Published articles of published knowledge bases, internal and external, in the default locale
  (title and body). Drafts, unpublished knowledge bases, other locales, and attachments are left
  out.
- Conversations of the shared inboxes an administrator chooses; none by default. Only
  conversations (no discussions or tasks) that are assigned, unassigned, or archived, not marked
  private, and changed within **Months of conversation history**. Authors are written as
  `Customer` or `Teammate`; no names, addresses, or attachments are taken. Text that people typed
  (signatures, quoted mail) can still contain them. Up to 2,000 messages of one conversation.
- Internal comments only with **Include internal comments**.

## Individual inboxes are never read

Whether personal mail may be indexed is not decided, so the connector does not read it:

- Register the app with **Shared resources** only, never **Private resources**. Front then does
  not give the token individual inboxes at all. This is the first protection.
- The picker offers only inboxes that Front marks `is_private: false`, and each one is checked
  again before it is listed. A missing mark counts as individual.
- Before a conversation is listed, and again before any message or comment is read, its inboxes
  are read. A private conversation, or one that is also in an individual inbox, is skipped with its
  subject; one synced before is removed. If Front changes neither its `updated_at` nor its last
  message when it is added to an individual inbox, that is noticed at the next full pass.
- Drafts, shared or private, are never taken.
- The connector never calls the company-wide conversation list, the search, or a teammate's
  inboxes or conversations. `tests/test_connector_front.py` checks this.

## Set up the app at Front

An operator registers one OAuth app (<https://dev.frontapp.com/docs/create-and-manage-apps>):
in Front, **Settings > Company > Developers > Create app**, then add the **OAuth** feature.

1. Add the Rudix redirect URL.
2. Under features choose **Access resources**.
3. Namespaces: **Global resources** (teammates) and **Shared resources** (all shared workspaces
   that should be synced). Do not choose **Private resources**.
4. Permissions: **Read** only, for knowledge bases, inboxes, conversations, messages, comments,
   and teammates. No Write, Delete, or Send.
5. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` with the key `front`.

Front has no scope parameter; the permissions of the app decide. The endpoints document these
scopes: `knowledge_bases:read`, `inboxes:read`, `conversations:read`, `messages:read`,
`comments:read`, `teammates:read`.

A customer's Front **administrator** signs in (Front requires an administrator for OAuth apps).
An app is private to the Front company that created it until Front publishes it, so offering it
to other companies needs Front's partner process.

Access tokens last one hour and are refreshed; a refresh token lasts six months and Front hands
out a new one only in its last day, so a connection that does not sync for that long must sign in
again. Front documents no address to revoke a token: after disconnecting, the customer removes
the app in Front.

## Settings

| Setting | Default |
|---|---|
| Knowledge base and shared inboxes | knowledge base only |
| Include internal comments on conversations | off |
| All teammates may read internal knowledge base articles | off |
| Everyone may read external knowledge base articles | off |
| Months of conversation history (30 days each) | 12 |

## Access

Readers are teammates with type `user` who are not blocked. Visitors, bots, and blocked accounts
are never readers. An email address opens documents only to the Rudix member it belongs to; Front
does not say whether it verified it. There is no account linking: Front's token names the company,
not the person.

| Source | Rudix access |
|---|---|
| Article of an external knowledge base | teammates |
| The same, with "Everyone may read external articles" on | public in the company |
| The same, but in a hidden category (or below one, or an unknown one) | teammates |
| Article of an internal knowledge base | **unknown (closed)** |
| The same, with "All teammates may read internal articles" on | teammates |
| Another knowledge base type | unknown |
| Conversation | teammates with access to the inbox it was listed in |

An internal knowledge base can be limited to teammate groups, and the API does not say so. That is
why its articles stay closed until an administrator confirms that none is limited.

An external knowledge base can ask its visitors to log in
(<https://help.front.com/en/articles/1406272>), and the API does not say so either. Teammates see
external articles inside Front in both cases, so they are the readers until an administrator
confirms that no external knowledge base needs a login.

A conversation in several chosen inboxes gets the readers of the first one (by inbox id): never
more people than may open it, sometimes fewer. A change of inbox or teammate members arrives
with the next sync.

## Sync and limits

Front has no change list for articles and none that names what left an inbox, so every sync lists
all chosen knowledge bases and inboxes. A delta reads and reports only what changed; what was not
listed is read by id before it is removed. Many removals at once lead to a full pass with the
delete guard.

Front allows an OAuth partner integration 120 requests a minute per company
(<https://dev.frontapp.com/docs/rate-limiting>). One article costs about four requests when it is
new (list, read, read again for the text with its knowledge base), one conversation about five.
A first sync of 1,000 items therefore takes more than half an hour; `429` answers make the run
wait as long as `Retry-After` says. One page of a listing sends fewer than 60 requests, also when
it finds nothing to report, so that a pause never makes it start over for good. Reading group
members waits up to a minute itself, at most twice per call.

All calls are `GET` requests to `api2.frontapp.com`. Next links are only checked (Front's hosts,
the same path) and their page token is taken over; redirects, such as for merged conversations,
are not followed.

## Terms

No developer terms of Front that restrict indexing or AI use of a customer's content by an
integration were found; the developer agreement itself could not be read. Check Front's partner
terms before offering the connector.

## Not verified

The tests use a simulated service written from the API reference; they cannot prove what a real
account does.

- That OAuth tokens may read the knowledge base content endpoints. Front announced OAuth for all
  scopes, including knowledge bases, in March 2025
  (<https://community.front.com/api-news-updates-40/expanded-oauth-scopes-are-finally-here-2277>);
  an older post said an API token was needed.
- That a help center visible to teammate groups only is always an **internal** knowledge base.
  If an external one could be limited that way, its articles would be shown too widely.
- That `updated_at` of a conversation changes with a new or edited comment (a new message changes
  the last message link). If not, comments arrive with the next new message.
- That unpublishing or moving an article changes its `updated_at`; a full pass finds it anyway.
- The exact form of the status filter (`q[statuses][]`), of the token answer (`expires_at`), and
  that `/inboxes/{id}/teammates` lists every teammate of an inbox open to a whole workspace.
- Whether Front names an individual inbox among a conversation's inboxes when the app has no
  **Private resources**. If it leaves it out, such a conversation is read as the shared
  conversation that Front then shows.
- The links `https://app.frontapp.com/open/<id>` that Rudix shows as the source address.

## Sources

- <https://dev.frontapp.com/docs/oauth>
- <https://dev.frontapp.com/docs/authentication>
- <https://dev.frontapp.com/docs/create-and-manage-apps>
- <https://dev.frontapp.com/docs/rate-limiting>
- <https://dev.frontapp.com/reference/response-body-structure>
- <https://dev.frontapp.com/reference/list-inboxes>
- <https://dev.frontapp.com/reference/list-inbox-access>
- <https://dev.frontapp.com/reference/list-inbox-conversations>
- <https://dev.frontapp.com/reference/get-conversation-by-id>
- <https://dev.frontapp.com/reference/list-conversation-inboxes>
- <https://dev.frontapp.com/reference/list-conversation-messages>
- <https://dev.frontapp.com/reference/list-conversation-comments>
- <https://dev.frontapp.com/reference/list-teammates>
- <https://dev.frontapp.com/reference/list-knowledge-bases>
- <https://dev.frontapp.com/reference/list-categories-in-a-knowledge-base>
- <https://dev.frontapp.com/reference/get-knowledge-base-article-with-content-in-default-locale>
- <https://help.front.com/en/articles/251136> (site visibility and teammate groups)
