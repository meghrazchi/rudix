# Freshdesk

Read-only connector for Freshdesk knowledge base articles and, when switched on, tickets.
Provider key `freshdesk`, package `backend/app/domains/connectors/providers/freshdesk/`.

## What is synced

- Published solution articles of all categories, folders, and subfolders (title and body), in the
  account's primary language. Drafts are left out. Translations are not read.
- Tickets, only when **Include tickets and their conversations** is on. Tickets hold personal data
  of your customers, so decide this with your privacy officer. The text is the subject, status,
  priority, type, tags, the question, and the replies. Authors are written as `Customer` or `Agent`;
  no names, email addresses, custom fields, or attachments are taken. Text that people typed
  (signatures, quoted mail) can still contain them.
- Private notes only with **Include private notes on tickets**.
- Only resolved and closed tickets, unless **Include tickets that are not resolved yet** is on.
  Spam and deleted tickets are never taken.

## Sign-in

Freshdesk's public API takes the API key of one agent (Basic authentication). Freshworks OAuth for
third parties is documented for Freshservice, Freshsales, and Freshchat, not for Freshdesk, so
it is not offered here.

1. Sign in as an **administrator** (needed to list agents) with **global** ticket access (needed
   for tickets). A separate integration agent is best.
2. Open your profile settings and copy the API key
   (<https://support.freshdesk.com/support/solutions/articles/215517>).
3. In Rudix, enter the subdomain (`acme` for `acme.freshdesk.com`) and the key.

Freshdesk has no read-only key: the key can do whatever its owner can. Rudix only sends `GET`
requests. It stores the key encrypted and sends it only to `<subdomain>.freshdesk.com`; redirects
and the addresses in `link` headers are not followed. Resetting the key in Freshdesk ends access.

## Settings

| Setting | Default |
|---|---|
| Include knowledge base articles | on |
| Include tickets and their conversations | off |
| Include tickets that are not resolved yet | off |
| Include private notes on tickets | off |
| Months of ticket history (by last update, 30 days each) | 12 |

## Access

Only full support agents are ever named as readers. Customers and collaborators are not.
An agent's email is used only when the agent is verified (`contact.active`).

| Source | Rudix access |
|---|---|
| Folder "All users", every parent folder too, category in a portal | everyone |
| "All users" below a limited folder, or category in no portal | agents |
| Logged in users, agents, companies, bots, contact or company segments | agents |
| Folder visibility missing or unknown, or a folder that cannot be read | unknown (closed) |
| Ticket | agents with global access, agents with group access who are in its group, and the assigned agent |
| Ticket without a group | agents with global access and the assigned agent |
| Ticket answer without `group_id` | unknown (closed) |

Agents with restricted access read only the tickets assigned to them. Watchers, shared access, and
view-only (contribution) groups are not read, which can only close something. "Logged in users"
is narrowed to agents because the customers of a help desk are not the people of your workspace.

## How changes arrive

- Articles have no list of changes: every sync walks the whole knowledge base, so edits, moves,
  visibility changes, and deletions arrive with the next sync.
- Tickets are listed by `updated_since`. Deleted and spam tickets come from the `deleted` and
  `spam` filters. After 29 days without a sync the next run is a full pass.
- Agent and group changes arrive through the group members, read after every sync.
- A sync that would remove at least 20 and at least half of the known articles (or tickets)
  removes none and asks for a full pass. A full pass reads each missing item by id before it is
  removed.

## Limits

- Requests per minute for the whole account, shared with your other integrations: Growth 100,
  Pro 400, Enterprise 700, trial 50. The ticket list has a lower limit (40, 100, 200). On 429 the
  run waits as long as Freshdesk says.
- One sync costs about one request per folder and page of articles, and one per ticket for its
  conversations. Reading a changed article costs one request per folder level and one for its
  category.
- At most 5,000 folders, 50,000 articles or tickets, and the oldest 1,000 conversations of a
  ticket.
- An answer may have 20 MB. When a page of the conversations of a ticket is larger, the ticket is
  synced with the conversations before it and a note that some are missing.
- Freshdesk archives closed tickets after 120 days without activity. The ticket list is not
  documented to include archived tickets; expect them to be missing, and to be removed by a full
  pass.
- The ticket search (`/api/v2/search/tickets`, at most 10 pages) is not used.

## What the tests cannot prove

The tests use a simulated service and handwritten answers, never a real account. Not proven:

- that the API shows the published text of an article that also has an unpublished draft;
- whether `folders` of a category lists subfolders too (both cases are handled);
- that a new private note or reply always changes the ticket's `updated_at` (a full pass would
  still find it);
- that `updated_since` combines with the `deleted` and `spam` filters;
- that `GET /tickets/{id}` answers for a deleted ticket with `deleted: true` or 404;
- that `visible_in_portals` is an empty list for a category in no portal;
- that agent answers carry `type` (an agent without it gets no access);
- that a subfolder cannot be seen by more people than its parent (the parent is applied anyway).

## Terms

No clause was found in Freshworks' public terms that forbids a customer's own integration from
indexing or AI use of the customer's data, but the research was not complete. Check
<https://www.freshworks.com/terms/> and <https://developers.freshworks.com/terms-of-use/> before
offering the connector to customers.

## Sources (checked 2026-12-27)

- API reference: <https://developers.freshdesk.com/api/> (authentication, pagination, rate
  limits, solutions, tickets, conversations, agents, groups)
- External app OAuth: <https://developers.freshworks.com/docs/app-sdk/v3.0/service_ticket/oauth-implementation-in-apps/oauth-in-external-apps/>
