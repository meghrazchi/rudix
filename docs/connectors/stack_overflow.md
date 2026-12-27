# Stack Overflow Internal

Read-only connector for Stack Overflow Internal (formerly Stack Overflow for Teams), API v3.
Provider key: `stack_overflow`. One connection reads one team. The public Stack Overflow and
Stack Exchange sites are refused.

## What is synced

| Item | Content of the document |
|---|---|
| Question | Title, tags, score, asker, status, the question, its comments, every answer (the accepted one first, marked, with its score) and the comments on each answer |
| Article (published) | Title, kind, tags, score, author, text, comments |
| Collection | Title, description, curator and the titles of the questions and articles in it |

Drafts, deleted posts, users, tags, votes, images and attachments are not synced.

## Setup at the provider

1. Sign in as an **administrator** of the team. Only administrators see the e-mail addresses of
   members, and Rudix matches members by address. A token of someone else is refused.
2. Basic and Business: your avatar, Account settings, Personal access tokens, Create a new PAT.
   Choose the team, pick an expiration date and leave **write access** off. A token deactivates
   with its user.
3. Enterprise: use an API access token of your site (see its `/api/docs/authentication` page),
   read-only. Tokens from the OAuth flow and from the API explorer end after 24 hours unless
   they were requested with `no_expiry`; a connection with such a token stops after a day.
4. In Rudix, enter the team address and the token.

| Plan or site | Team address |
|---|---|
| Basic, Business | `https://stackoverflowteams.com/c/<team>` |
| Enterprise, main site | `https://<site>.stackenterprise.co` or your own domain |
| Enterprise, private team | the same, followed by `/c/<team>` |

A domain of your own must resolve to public addresses only; the connection goes to the checked
address. A site that is reachable only inside a private network cannot be connected.

### Settings

`address` and `token` are asked at sign-in. Advanced, both on by default:

| Setting | Meaning |
|---|---|
| `include_articles` | Turn off when the plan has no articles |
| `include_collections` | Turn off when the plan has no collections |

## Sign-in and scopes

A token typed in by an administrator, sent as `Authorization: Bearer`, never in an address.
A personal access token has no scope list: it reads what its user can read, and writes only
when write access is ticked. Rudix sends GET requests only.

OAuth is not offered. Its tokens last 24 hours without a refresh token, unless the never-ending
`no_expiry` scope is asked for, and it starts on the address of each customer's own site.
For the same reason there is no account linking.

## Access

Every item is readable by **the members of the connected team** and nobody else: one group,
filled from the team's user list. Nothing is ever marked public. A member without a visible
address matches nobody. An address opens documents only to the Rudix member it belongs to.

- API v3 has no setting that limits who reads a published question, article or collection. The
  `permissions` of an article name who may **edit** it, so they are not used.
- A private team is its own connection, with its own user list.
- Changing the team address gives items another group, so old items never get the members of
  the new team.
- Membership changes reach Rudix when groups are refreshed at the end of a run. If the list
  cannot be read (for example the token's user is no administrator any more), the stored
  members stay and expire after seven days.
- `unknown` access does not occur: the rule above holds for everything the API returns.

## Changes and deletions

API v3 has no list of changes that every token can use, so each run walks all lists. A question
or article is read again when its title, tags, dates, score or counts look different;
collections are read every run. An item that no list shows is asked for by id before it is
removed. When very many are missing at once, a full pass decides, with the delete guard of the
sync engine.

A **comment** that is edited, or added to an answer, and a change of the accepted answer or of
an answer score may not change anything the list shows. Such a change arrives with the next
change of the question, or with the next full pass, which reads every listed item again
(every `CONNECTOR_SYNC_FULL_PASS_DAYS` days).

## Limits

- Lists are read 100 rows at a time; a question costs one request for its answers, plus one
  per commented post.
- Documented limits: 50 requests per 2 seconds, a bucket of 5,000 refilled with 100 a minute,
  and daily limits. Enterprise subscriptions started or renewed since 1 October 2025 have low
  daily limits (500 calls per application), so the first sync of a large site can take days.
  Rudix waits as the `429` answer says.
- A question, article or collection that the API refuses (4xx) is listed without its text and tried
  again; the others go on.
- At most 30,000 items per team, 300 answers per question, 1,000,000 characters per document.

## Terms

The Business and Enterprise terms of Stack Internal have no clause about indexing or AI use of
the customer's own content, and name the API as part of the service. They limit access to
means they permit and to the customer's internal business. The customer should check their own
contract before connecting.

## What the tests cannot prove

The tests use a fake and a simulated service written from the OpenAPI description. They cannot
show that a real site answers like that, that a token of an administrator really sees the
addresses, or what the limits are for a given plan.

## Not verified

- Whether `/users` leaves out deactivated users. If it lists them, a deactivated person who is
  still a Rudix member with the same address keeps access to the synced documents.
- Whether the addresses in `/users` are verified by the provider (on Enterprise they come from
  SAML or SCIM).
- Whether a personal access token needs more than the administrator role to see addresses.
- The behavior of private teams under `/api/v3/teams/{team}`, and whether `{team}` takes the
  name from the web address or only a number.
- Whether every Enterprise version accepts the `sort` values used here.

## Sources

- OpenAPI description of API v3: <https://api.stackoverflowteams.com/v3/swagger.json>
- Basic and Business API v3: <https://support.stackenterprise.co/support/solutions/articles/22000294561-stack-internal-community-api-v3>
- Enterprise API v3 and daily limits: <https://support.stackenterprise.co/support/solutions/articles/22000294545-stack-internal-community-api-v3>
- Overview and rate limits: <https://support.stackenterprise.co/support/solutions/articles/22000294520-api-v3-overview>
- Personal access tokens: <https://support.stackenterprise.co/support/solutions/articles/22000294559>
- OAuth and PKCE: <https://support.stackenterprise.co/support/solutions/articles/22000294542-secure-api-token-generation-using-oauth-with-pkce>
- Terms: <https://policies.stackoverflow.co/internal/business-terms-of-service/>, <https://policies.stackoverflow.co/internal/enterprise>
