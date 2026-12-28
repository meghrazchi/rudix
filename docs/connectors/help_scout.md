# Help Scout connector

Key: `help_scout`. Read-only.

## What is synced

- **Docs articles** (default): the published version of every published article of every
  collection the key can see. Unpublished articles and drafts are never read.
- **Conversations of shared inboxes** (off until an administrator chooses inboxes): the subject and
  the sent messages of active, pending, and closed conversations changed in the last
  `history_months` (default 12). Spam, deleted, and draft conversations are left out, as are draft
  and hidden messages. Internal notes are included only with `include_notes` (default off).
- Not synced: attachments, images, customer profiles, names and addresses of people, saved
  replies, Beacon messages, ratings, reports.

## Setup

The Docs API and the Inbox (Mailbox) API have different sign-ins, so one form asks for both. Do
this as an Owner or Administrator: both keys can see what that user can see.

1. **Docs API key**: your profile, Authentication, API Keys, generate a key.
2. **App**: your profile, My Apps, Create My App. Any redirect URL will do (Help Scout names
   `https://www.google.com` for this case). Copy the App ID and App Secret.
3. In Rudix, type the three values, then choose what to sync.

Rudix uses the client credentials flow, which Help Scout offers for internal integrations: an
access token lasts two days and is asked for again with the ID and secret. There is no refresh
token and no scope choice. Help Scout has no read-only keys or apps: the Docs key and the token
could also write. The connector sends only GET requests, plus the one token request.

The app is required also when only Docs are synced, because only the Inbox API lists the users
who may read private content.

| Setting | Default | Meaning |
|---|---|---|
| `sources` | Docs articles | Docs, and any shared inboxes |
| `include_notes` | off | Internal notes become part of a conversation |
| `history_months` | 12 | 1 to 120 months of conversations |

## Who can find what

| Content | Readers |
|---|---|
| Public collection on an active, public Docs site without sign-in restriction | Everyone |
| Private collection | Users of the account |
| Public collection on a site that is inactive, not public, restricted, or whose restriction cannot be read | Users of the account |
| Article in a category that is not public, or cannot be checked | Users of the account |
| Article in several categories, one of them not public | Users of the account |
| Public collection whose categories change while they are read | Users of the account, until the next sync |
| Collection whose visibility is missing or unknown | Nobody (`unknown`) |
| Conversation | Users of its inbox, as `GET /v2/users?mailbox=` lists them |

- "Users of the account" is a group of users who have signed in at least once (owners,
  administrators, users, light users). Teams and invitations nobody accepted are left out.
- Visitors of a restricted Docs site are decided by the customer's own sign-in page, which Rudix
  cannot ask. They get nothing through Rudix.
- **Two accounts**: the users of the app are named as readers of Docs content only when something
  shows that the Docs key reads the same account (the creator of the collection or site is one of
  its users, or the contact inbox of the site is one of its inboxes). Otherwise private content is
  `unknown`. This can also happen when all creators have left and a site has no contact inbox.
- Addresses: the primary address of a user is used to match Rudix members. Help Scout does not say
  whether a changed address is verified again. An address opens documents only to the Rudix member
  it belongs to.
- Groups name the Help Scout account. After new keys of another account, nobody of that account
  gets what the old one had; a sync that is running at that moment fails and the next one reads
  everything.
- A change of access reaches Rudix with the next sync: every run lists everything, and group
  members are read again. Access of an article is also read again with its text.

## A collection or inbox that Help Scout refuses

When the list of a chosen collection or inbox answers 403 or 404 and the rest of the run works,
its items must not keep their readers. A sync of changes removes them in that run (as
`permission_revoked`). A full pass removes each after asking for it and its list by id. The group
of a refused inbox is also emptied, so nobody keeps access through it. When Help Scout gives the
list again, the items come back with the next sync. A limit (429), a server error, or a timeout
removes and closes nothing, and neither does another unclear answer (400, 422).

One case is slower: when a **full pass** misses a large share of all items at once, the shared
delete guard holds the removal until a second full pass misses them too. Until then refused
**articles** keep their readers (conversations are already closed by their empty group).

## Syncing and limits

- Neither API names every change, so every run lists all chosen articles and conversations. Text
  is downloaded only for what is new or changed. Known items that a list no longer shows are read
  by id before they are removed; one that is still there gets the readers it has now.
- Docs API: 2000 requests per 10 minutes for one site, more for several. Reading one public article
  takes about five requests (article, collection, site, restriction, categories), so a large first
  sync pauses for the limit and goes on.
- Inbox API: the limit is shared by the whole Help Scout account and depends on the plan.
- A list answer over 10 MB is asked for again in smaller pages. A conversation keeps its newest
  500 messages (20 pages of 25) and at most one million characters.

## Terms

The Help Scout [terms of service](https://www.helpscout.com/company/legal/terms-of-service/)
(section 4.1) allow API use for the customer's internal use in connection with its subscription.
No rule against indexing or AI use of a customer's own content by the customer's tools was found
there. Separate API policies it mentions were not checked. Each customer creates its own keys.

## What the tests cannot prove

The tests run against a simulation written from the documentation, without any account.

Not verified in an official page:

- That `GET /v2/users/me` returns `companyId` for a client credentials token.
- That `GET /v2/users?mailbox=` includes exactly the people who may open the inbox (Help Scout
  says owners and administrators see all inboxes).
- That light users may open private collections ("all Help Scout users" may).
- That a user who has not accepted the invitation has no `lastVisit`.
- That user and inbox ids are unique across Help Scout accounts.
- That the list of categories names every category, also one that is not public. Only the page of
  the category object mentions its visibility.
- That articles in no category are shown on a public site (they are taken to be public).
- What the restriction endpoint answers on a plan without Restricted Docs. If it refuses, public
  articles are readable by users of the account only.
- The exact wrapper of single Docs records (the pages disagree; both forms are read).
- The query parameter for further pages of threads (`page` is assumed).
- That `userUpdatedAt`, `customerWaitingSince`, `preview`, or the message count changes with every
  edit of a conversation. An edit that changes none of them is not picked up until one does.
- The `Retry-After` form of a Docs API limit (without one, the run waits 60 seconds).

## Sources

- [Inbox API authentication](https://developer.helpscout.com/mailbox-api/overview/authentication/),
  [rate limiting](https://developer.helpscout.com/mailbox-api/overview/rate-limiting/),
  [users](https://developer.helpscout.com/mailbox-api/endpoints/users/list/),
  [resource owner](https://developer.helpscout.com/mailbox-api/endpoints/users/me/),
  [inboxes](https://developer.helpscout.com/mailbox-api/endpoints/inboxes/list/),
  [conversations (v3)](https://developer.helpscout.com/mailbox-api/endpoints/conversations/list-v3/),
  [one conversation (v3)](https://developer.helpscout.com/mailbox-api/endpoints/conversations/get-v3/),
  [threads (v3)](https://developer.helpscout.com/mailbox-api/endpoints/conversations/threads/list-v3/)
- [Docs API](https://developer.helpscout.com/docs-api/),
  [collections](https://developer.helpscout.com/docs-api/collections/list/),
  [collection object](https://developer.helpscout.com/docs-api/objects/collection/),
  [categories](https://developer.helpscout.com/docs-api/categories/list/),
  [articles](https://developer.helpscout.com/docs-api/articles/list/),
  [one article](https://developer.helpscout.com/docs-api/articles/get/),
  [site object](https://developer.helpscout.com/docs-api/objects/site/),
  [site restrictions](https://developer.helpscout.com/docs-api/sites/restrictions/get/),
  [status codes](https://developer.helpscout.com/docs-api/docs-status-codes/)
- [Private collections](https://docs.helpscout.com/article/128-browse-private-collections-and-articles),
  [light users](https://docs.helpscout.com/article/1464-light-users)

The v2 conversation list is deprecated (removal on 2027-03-01), so the connector uses v3.
