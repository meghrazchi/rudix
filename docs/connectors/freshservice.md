# Freshservice

Read-only connector for Freshservice knowledge base articles and, when switched on, tickets.
Provider key `freshservice`, package `backend/app/domains/connectors/providers/freshservice/`.

## What is synced

- One workspace per connection. An account without workspaces offers "Whole service desk".
- Published solution articles (status 2, approval not needed or approved, not in the trash) of all
  categories, folders, and subfolders: title and body. Drafts, articles in review or waiting for
  approval, and translations are left out. An article that links to another site is its title and
  that address; the site is not read.
- Tickets, only when **Include tickets and their conversations** is on. Tickets hold personal data,
  so decide this with your privacy officer. The text is the subject, status, priority, type, the
  question, and the replies. Authors are written as `Requester` or `Agent`; no names, email
  addresses, tags, custom fields, or attachments are taken. Text that people typed (signatures,
  quoted mail) can still contain them.
- Private notes and forwarded messages only with **Include private notes on tickets**.
- Only resolved and closed tickets, unless **Include tickets that are not resolved yet** is on.
  Spam and deleted tickets are never taken.

Freshservice for MSPs is refused: its requesters are people of other companies.

## Sign-in

An API key (Basic authentication), not OAuth. Freshworks does offer OAuth for Freshservice, but:

- the documentation offers it to external apps that are submitted to the Freshworks Marketplace,
  and each account signs in on an address of its own;
- the scopes the permission calls need can also write (`freshservice.agents.manage` to list
  agents, `freshservice.requesters.edit` to list the members of a requester group).

Steps:

1. Sign in as an **account administrator**. A separate integration agent is best. It must be able
   to see every solution folder, and, for tickets, every ticket of the workspace.
2. Open your profile settings and copy the API key
   (<https://api.freshservice.com/#authentication>).
3. In Rudix, enter the subdomain (`acme` for `acme.freshservice.com`) and the key, then choose the
   workspace.

Freshservice has no read-only key: the key can do whatever its owner can. Rudix only sends `GET`
requests. It stores the key encrypted and sends it only to `<subdomain>.freshservice.com`;
redirects and the addresses in `link` headers are not followed. Resetting the key ends access.

## Settings

| Setting | Default |
|---|---|
| Workspace | chosen after sign-in |
| Include knowledge base articles | on |
| Include tickets and their conversations | off |
| Include tickets that are not resolved yet | off |
| Include private notes on tickets | off |
| Months of ticket history (by last update, 30 days each) | 12 |

## Access

| Folder visibility of an article | Rudix access |
|---|---|
| All, or Logged in users, category names a portal, workspace not restricted | everyone |
| The same in a restricted workspace or a category that names no portal | agents of the workspace |
| Agents | agents of the workspace |
| Agent groups | members of those groups who belong to the workspace |
| Departments | active requesters of those departments |
| Requester groups | active requesters in those groups |
| Departments or requester groups, category that names no portal | nobody |
| Visibility missing or unknown, or its list of ids missing | unknown (closed) |
| A folder above that cannot be read, or an `ancestry` that cannot be understood | unknown (closed) |
| A folder that does not name its category | unknown (closed) |
| Any `sub-folders` call of the category refused or answered with 404 | the whole category unknown (closed) |

A category names a portal when `visible_in_portals` holds at least one. An empty list, `null`, and
an answer without the field all count as no portal. The API reference offers the field only for
accounts with several portals. If yours has one portal and Freshservice leaves the field out, open
articles reach agents only, and articles for departments or requester groups reach nobody.

A subfolder is readable only by those whom it and every folder above it allow. "Everyone" means
every member of your Rudix organization: connect only a help desk whose requesters are your own
people. Observers of agent groups, the "Managed by" groups of a folder, and agents who are not in
the listed departments or requester groups are not named, which can only close something.

| Ticket | Rudix access |
|---|---|
| Private notes off | the assigned agent and the requester, when active |
| Private notes on | the assigned agent, when active |
| Answer without `responder_id` or `requester_id` | unknown (closed) |

Which other agents may open a ticket depends on the permissions of their roles, which the API does
not describe, so group members, other agents, and administrators are **not** named.

Freshservice does not say that it verified the email addresses of agents and requesters. An
address opens documents only to the Rudix member it belongs to. There is no account linking.

## How changes arrive

- Articles have no list of changes: every sync walks the whole knowledge base, so edits, moves,
  visibility changes, unpublishing, and deletions arrive with the next sync.
- Tickets are listed by `updated_since`. Deleted and spam tickets come from the `deleted` and
  `spam` filters. A ticket moved to another workspace, or deleted permanently between two syncs,
  is found by the next full pass.
- Agent, group, and department changes arrive through the group members, read after every sync.
- A sync that would remove at least 20 and at least half of the known articles (or tickets)
  removes none and asks for a full pass. A missing article is read by id, with its folder, before it
  is removed; one that is still published in a folder the key can open stays.
- A folder that the key may not open (`folder_access_denied`) is left out and its articles are
  removed. When every folder is refused, the run fails. When only the list of its subfolders is
  refused, the whole category stays closed to everyone, because any folder of it could lie below
  that one. When the folder list of a category breaks off, that category is left out. A timeout or
  server error ends the run and removes nothing. A page of articles or tickets of more than 20 MB is
  asked for again in smaller pages; a single article or ticket that is still larger is passed over
  and stays as it was.

## Limits

- Requests per minute for the whole account, shared with your other integrations: Starter 100,
  Growth 200, Pro 400, Enterprise 500. Some calls have lower limits (ticket, agent, and requester
  lists: 40 to 140). On 429 the run waits as long as Freshservice says.
- One sync costs about one request per category, one per folder for its subfolders, and one per
  folder and page of articles. A ticket costs one for its conversations and up to two for its
  people. Reading a changed article costs about five.
- Members of departments and requester groups need the list of all active requesters (100 per
  request). With very many requesters on a small plan the limit can stop that list; such groups
  then keep their earlier members and are emptied after 7 days without a full read.
- At most 2,000 folders per category, 50,000 articles or tickets, and the oldest 1,000
  conversations of a ticket. Freshservice advises against page numbers above 500, which a first pass
  over more than 5,000 tickets needs (ten tickets a page), so such a pass can be slow.

## Not verified

The tests use a simulated service written from the documentation, never a real account.

- Whether the folder list of a category also lists subfolders, and whether `sub-folders` names all
  levels or only the nearest (all cases are handled).
- That a subfolder cannot be seen by more people than its parent (the parent is applied anyway).
- Whether agents outside the listed departments or requester groups can also see such a folder.
- What `visible_in_portals` holds in an account with a single portal, and whether a portal itself can
  be limited to some employees.
- The answer of `/api/v2/workspaces` for an account without workspaces (403 `require_feature` and
  404 are handled).
- That the agent list carries `workspace_ids` and `member_of` (an agent without them is not named
  in a group of a workspace).
- That a published article with unpublished changes shows the published text.
- That `updated_since` combines with the `deleted` and `spam` filters, and that a new reply or
  note always changes the ticket's `updated_at` (a full pass still finds it).
- What `/api/v2/tickets/{id}` answers for an archived ticket. The ticket list leaves archived tickets
  out, so they are not found anew; a known one stays only while its own address still answers.

## Terms

No clause was found in Freshworks' public terms that forbids a customer's own integration from
indexing or AI use of the customer's data, but the research was not complete. Check
<https://www.freshworks.com/terms/> and <https://developers.freshworks.com/terms-of-use> before
offering the connector to customers.

## Sources (checked 2026-12-27)

- API reference: <https://api.freshservice.com/> (authentication, pagination, rate limit,
  workspaces, solution categories, folders, articles, tickets, conversations, agents, agent
  groups, requesters, requester groups)
- Folder visibility: <https://support.freshservice.com/support/solutions/articles/156540>
- External app OAuth: <https://developers.freshworks.com/docs/app-sdk/v3.0/service_asset/oauth-implementation-in-apps/oauth-in-external-apps/>
