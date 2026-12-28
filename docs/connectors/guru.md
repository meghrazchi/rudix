# Guru

Read-only sync of knowledge cards (key `guru`).

## What is synced

- The published cards of the collections an administrator chooses. Each card becomes one document
  with its title, collection, folder path, tags, verification state, and text.
- Not synced: drafts, archived cards, card comments, card attachments, announcements, answers,
  knowledge agents, and Guru sources from other systems.

Guru has no list of changes, and a permission change does not touch a card, so every run reads the
whole card list again. Unchanged cards are not embedded again. A card that is missing from the list
is read by id before it is removed. A change of a folder name, a tag, or the verification state is
part of the document and therefore embeds the card again.

## Setup

Guru signs in with a **user token** (Basic authentication with the user's email address). Guru also
has OAuth2 clients, but they are created inside one workspace and switched on by Guru support, so
they cannot serve as one Rudix app for every customer. Guru's collection tokens are read-only but
open a single collection, so they are not used.

1. In Guru, sign in as a user who can open every collection to be synced. Create a user token
   ([how to](https://help.getguru.com/docs/gurus-api)).
2. In Rudix, connect Guru with that email address and token.
3. Choose the collections.

A user token can also write: it has all rights of its user. Rudix only sends `GET` requests, and
only to `api.getguru.com`. Use a dedicated user with no more rights than needed, and check that this
user can read collection access, folder permissions, and group members.

| Setting | Default | |
|---|---|---|
| Collections | none, required | from 1 to 100 |
| Only verified cards | off | leaves out cards that wait for verification |

## Access

| Card | Readers in Rudix |
|---|---|
| Shared with the team | the groups with a role in its collection, and the groups with a permission on a folder of the card (including folders above it) |
| Public | the same as shared with the team; a public link widens nothing |
| Private (restricted) | the author and the people and groups it is shared with, as far as they are also in a group of the collection |
| Sharing not stated, or collection access unreadable | nobody (`unknown`) |

- Groups are sent by id; their members come from the group member list. Only members with status
  `ACTIVE` are readers. A custom role without the right to view the collection is left out.
- A group that cannot be read is left out (the engine empties it after seven days); a deleted group
  has no members. A folder whose permissions cannot be read adds no readers.
- People are matched by email address. Guru's documentation does not say that an address is
  verified, so an address opens documents only to the Rudix member it belongs to.
- There is no account linking: it needs an OAuth sign-in.
- Private cards are only visible to the sync when they are shared with the connecting user. Others
  are not synced.
- When a card has more collaborators than one answer holds (25), only the first ones are read.
- Permission changes reach Rudix with the next sync; the text is read again with the access of that
  moment.

## Limits and errors

- Guru publishes no request limit. An answer 429 makes the run wait for `Retry-After` (60 seconds
  when absent).
- Card lists hold at most 50 cards, group member lists 100. The paging token is taken from the
  `Link` header, only when the link stays on `api.getguru.com`.
- A chosen collection that was deleted, or that the user no longer sees, is left out and the others
  go on. Its cards are removed when Guru says for each one that it is gone or closed to the user;
  many at once wait for a second full pass. When none of the chosen collections is visible, the
  run ends without removing anything.
- An answer 4xx about one card says nothing about the others: without readable folders or sharing
  the card is synced with fewer readers or none, and it is not removed unless it is gone.
- At most 50,000 cards per connection. With more, the run ends with a message to choose fewer
  collections, is not tried again by itself, and removes nothing.

## Terms of use (check before offering this connector)

Guru's [developer agreement](https://www.getguru.com/developer-agreement) governs use of the API.
It contains wording that limits the API to non-production development and demonstration, wording
that also allows deployment to customers from the developer's own environment, and it forbids
listing an integration in a marketplace without Guru's written consent. It does not clearly say
whether a third party may index content or use it with AI. **Get a legal review, or Guru's written
consent, before offering this connector to customers.**

## What the tests cannot prove

The tests use a simulated service written from the API reference; no real workspace was used.

### Not verified

- Whether search results carry the folders (`boards`) of a card. Without them, one extra call per
  card reads them.
- What `GET /folders/{id}/parent` answers for a top-level folder. A home folder or "not found" both
  end the path.
- Whether a user without administrator or owner rights may read collection access, folder
  permissions, and group members, and whether the "All Members" group lists its members like any
  other group.
- That a restricted card still needs collection access also for its author.
- The address of a card in the web app (`https://app.getguru.com/card/<slug>`).
- How Markdown blocks appear in `content` (their source attribute is read when present).

## Sources

- [Authentication](https://developer.getguru.com/reference/authentication),
  [API tokens](https://developer.getguru.com/docs/user-tokens-vs-collection-tokens),
  [OAuth2 clients](https://developer.getguru.com/docs/oauth2-clients)
- [Pagination](https://developer.getguru.com/docs/paging),
  [listing cards](https://developer.getguru.com/docs/listing-cards),
  [search](https://developer.getguru.com/reference/getv1searchquerysearchcardmgr),
  [get card](https://developer.getguru.com/reference/getv1cardsgetextendedfact),
  [card folders](https://developer.getguru.com/reference/getv1cardsgetfactfolders)
- [Collections](https://developer.getguru.com/reference/getv1collectionsgetcollections),
  [collection access](https://developer.getguru.com/reference/getv1collectionsgetcollectionaccess),
  [parent folder](https://developer.getguru.com/reference/getv1foldersgetparentfolder),
  [folder permissions](https://developer.getguru.com/reference/getv1foldersgeteffectivepermissions),
  [group members](https://developer.getguru.com/reference/getv1groupsgetgroupmembers)
- [Who can view a card](https://help.getguru.com/docs/determining-card-viewing-public-and-restricted-cards),
  [permissions](https://help.getguru.com/docs/how-to-permission-a-source-or-collection)
