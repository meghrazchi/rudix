# Discourse connector

Key `discourse`. Reads the topics of chosen categories of one Discourse forum, with their posts.
Read-only: every request is a `GET`.

## What is synced

- One document per topic: title, category, tags, and each post with its author and time.
- Only regular and moderator posts that are not hidden, deleted or withdrawn.
- Never: private messages, whispers, small action notes, unlisted or deleted topics, shared
  drafts.
- Subcategories are categories of their own: choose each one you want.
- A topic is read up to 1,000 posts; a longer one ends with `[truncated]`. At most 100 categories
  and 50,000 topics for one connection.
- Attached files and images are not read (only the text of an image description).

## Setup at the forum

1. Choose an administrator account, best one made for Rudix that mutes no tags or topics.
2. Admin, Advanced, API keys, "Add API key": user level **Single User** with that username, scope
   **Read-only**.
3. In Rudix enter the forum address, the username and the key, then choose the categories.

Discourse revokes keys that were unused for 180 days (site setting
`revoke_api_keys_unused_days`).

### Why this scope

- **Read-only** allows `GET` requests only. A key can never do more than its user.
- **Granular** scopes are not enough: listing group members is only offered together with adding
  and removing members, and listing categories with their groups needs the user's own rights.
- **Administrator**: only an administrator is told which groups may read a category and the email
  addresses of members.

A Read-only key can read more than Rudix asks for, such as the private messages of its user.
Rudix requests none of them.

### Settings

| Setting | Meaning |
| --- | --- |
| Categories (`category_ids`) | The categories to sync |

Sign-in fields: `address` (with a subfolder if the forum uses one), `api_username`, `api_key`.

## Access

- All three category permissions (see, reply, create) allow reading.
- A category without restriction is **public** only when a request without any key can read it.
  On a forum that requires a login, it belongs to all active members instead.
- A restricted category belongs to its listed groups. `everyone` and `logged_in_users` mean all
  active members. `anonymous_users` adds nobody.
- Administrators can open every category in Discourse, but get no access in Rudix unless they are
  in a listed group.
- Active members: not suspended, not pending, not staged, not a system account.
- The automatic groups (`admins`, `moderators`, `staff`, trust levels) are worked out from the
  member list. Other groups are read by id.
- Rudix reads email addresses only to match members: an address opens documents only to the Rudix
  member it belongs to. Discourse confirms addresses at activation; with single sign-on, whether
  an address is verified depends on the identity provider. Every read of the addresses is
  recorded in the forum's staff action log.
- `unknown`: a category answer that does not say whether it is restricted or who its groups are.

## How changes arrive

Discourse has no change list. Every sync walks the topic lists of the chosen categories, and
reads 100 of the topics that look unchanged again, each time the next ones.

| Change | Arrives |
| --- | --- |
| New topic or reply, deleted post, new title or tags, category rename | Next sync |
| Deleted, unlisted or moved topic | Next sync (each is read by id before it is removed) |
| A category or topic the forum refuses to this key (403, 404) | Next sync: removed |
| Category permissions, group membership | Next sync, without reading topics again |
| Edit of an existing post, a post hidden by flags or staff | When the topic is read in its turn |

Discourse does not move a topic up when an existing post is edited (except a wiki first post), so
the lists cannot show it. With an hourly sync the turn of a topic comes with every sync for up to
100 topics, within a day for 2,400, and at the latest with the full pass
(`CONNECTOR_SYNC_FULL_PASS_DAYS`). Start a full resync to apply an edit at once.

When the lists leave out a topic that still exists, a sync of changes reads it by id and gives it
the readers of today. A full pass keeps it only when a list shows it after all; a topic that the
API user has muted is removed. When a **full pass** misses a large share of all topics at once, for
example after a big category is refused, the shared delete guard holds the removal until a second
full pass misses them too.

## Limits

- Discourse allows 60 requests a minute for all admin API keys of a forum together
  (`DISCOURSE_MAX_ADMIN_API_REQS_PER_MINUTE`). One call of the connector stays below that, and a
  `429` is waited out. Other tools using admin keys share the limit.
- A first sync needs at least one request per topic.
- The member list takes one request per 100 accounts. On forums with many thousands of accounts
  it may need more than one run to be read, and group memberships that are not read for 7 days
  end.
- The category list to choose from comes from `site.json`. With the experimental lazy loading of
  categories switched on for the API user, it is incomplete.
- The host is checked and resolved for every client; requests go to the checked address.
  Redirects are not followed: enter the address the forum shows.
- A forum with a private address (intranet) cannot be connected.
- An address may be a public IPv4 number (not IPv6). It is checked like a name, for every call.
- A new forum address reads everything again. A sync that is running at that moment fails.

## Terms

Discourse is open-source software; content belongs to whoever runs the forum. The hosting terms of
discourse.org were not checked (see below).

## Not verified

Behaviour was taken from the documentation and the source code, not tried against a forum:

- That a Read-only key may call each address listed below on every version and hosting plan.
- The terms of discourse.org hosting on indexing or AI use by a third party.
- That `topic_ids` narrows a topic list on older versions (when ignored, the first page counts).
- Plugins that restrict single topics or posts further (the connector knows none of them).

## Sources

- <https://docs.discourse.org/>
- <https://meta.discourse.org/t/create-and-configure-an-api-key/230124>
- <https://meta.discourse.org/t/available-settings-for-global-rate-limits-and-throttling/78612>
- Source code (<https://github.com/discourse/discourse>): `config/routes.rb`,
  `app/models/api_key_scope.rb`, `app/models/category.rb`, `lib/topic_view.rb`,
  `lib/topic_query.rb`, `lib/post_revisor.rb`, and the controllers and serializers of categories,
  topics, posts, groups and users.

Addresses used: `/session/current.json`, `/site.json`, `/c/{id}/show.json`, `/latest.json`,
`/t/{id}.json`, `/t/{id}/posts.json`, `/admin/users/list/active.json`, `/groups/by-id/{id}.json`,
`/groups/{name}/members.json`.
