# Miro

Reads the text of chosen Miro boards, and the files uploaded to them. Read only.

## What is synced

| Item | In Rudix |
|---|---|
| A board | One document: sticky notes, text, shapes, cards, app cards and frames, grouped by frame |
| A PDF, DOCX or TXT file uploaded to a board | One document each |

- Frames, and the things inside one frame, are read top to bottom and then left to right.
- The change fingerprint of a board covers which texts are in which frame, not where they are.
  Moving things around does not embed a board again; the stored order stays until a text changes.
- Not read: images, embeds, connector lines, tags, comments, mind maps, Miro Docs and tables,
  and drawings. A file title without an extension is read only when the file is a PDF.

## Setup

1. Create an app at <https://miro.com/app/settings/user-profile/apps> with expiring access
   tokens. Set the redirect address of your Rudix installation and the scope `boards:read`.
   For an Enterprise organization also set `organizations:read` and `organizations:teams:read`.
2. Put the client id and secret into `CONNECTOR_OAUTH_CLIENTS` under `miro`.
3. An administrator signs in, installs the app in one team, and chooses boards.

A Miro sign-in belongs to one team. For another team, add another connection.

## Settings

| Setting | Meaning |
|---|---|
| `boards` | The boards to read, at most 100; an id or the link of a board |
| `include_documents` | Advanced, default on |
| `max_file_size_mb` | Advanced, 1 to 100, default 25 |

## Scopes

| Scope | Needed for |
|---|---|
| `boards:read` | Boards, items, members, and files |
| `organizations:read` | Optional, Enterprise company admin: member addresses |
| `organizations:teams:read` | Optional, Enterprise company admin: members of the team |

A token with a write scope is refused at sign-in.

## Access

Every board, and each file on it, has these readers:

| Sharing of the board | Readers in Rudix |
|---|---|
| Always | The members of the board |
| Team access is view, comment or edit | Also the members of the team, without team guests |
| Organization access is view, comment or edit | Also the internal members of the organization |
| Anyone with the link | Nobody is added: the link has to be known |
| Miro sends no sharing policy | Unknown: nobody |

No document is ever open to the whole Rudix organization.

**Addresses.** Miro names no address with a board member. Addresses come only from the member list
of the organization, which needs the Enterprise plan, a company admin, and the two optional
scopes. An address is used only for internal users (`organization_internal_admin` and
`organization_internal_user`), whose domain the organization has claimed and verified. Guests,
external users, and deactivated people are never matched by address.

**Without them** (any other plan, or a sign-in that is no company admin) people link their own Miro
account (Profile, Linked accounts). They choose the connected team at the sign-in; an account in
another team is refused. A team that lets only admins install apps has to allow the app first.

Miro keeps one token per person, app, and team, and a new sign-in ends the earlier one. Rudix
therefore offers no link to owners, admins, and people who made or last
signed in a connection of this provider, and does not link an account that a connection of the
organization uses. Use a dedicated account for the connection, also when several organizations share
a deployment: a second sign-in with the same account can end it.

Members of the board, team and organization are read again after every sync. When they cannot be
read, the stored members stay for at most seven days. Access through a Space (project), or given
to user groups, is not read unless Miro lists those people as board members.

## Sync and deletions

- Miro has no change log. Every run reads all chosen boards; unchanged boards and files are not
  stored or embedded again.
- A board that is deleted, moved to another team, or closed to the signed-in person is removed.
  When none of the chosen boards can be opened, the run fails and nothing is removed.
- A board that Miro refuses to describe, or whose answer is too large, does not stop the others. It keeps
  its last text and files until Miro answers again. After a full pass every missing item is read by id,
  and only what is really gone or closed is removed.
- A change run that misses at least 20 items and half of what it knew removes none and asks for a
  full pass.
- Miro names no version of a file. A file that was only moved on its board may be read again.

## Limits

- Miro allows 100,000 credits a minute for each user and app. A page of 50 items costs 100
  credits, a board 50, a page of organization members 500. At a limit the run waits until the
  time Miro names (`X-RateLimit-Reset`).
- At most 7,500 items of a board are read; the document then says that it is cut.
- At most 6,000 items (boards and files) for each connection.

## Security

- Only `GET` requests. The token goes to `api.miro.com` only, and redirects are not followed.
- Files are read without the token from the short-lived address Miro names, and only from hosts
  ending in `.miro.com`, over HTTPS. A file served from another host is left out.
- Disconnecting revokes the token at Miro and deletes it in Rudix. The app stays installed in the
  team until it is removed there.

## Terms

The [Miro Developer Terms of Use](https://miro.com/legal/developer-terms-of-use/) ask for the
consent of users to store their content, for encrypted storage, for deletion of all data within
14 business days after the app is removed, and forbid sharing data with third parties (section
5.1). Sending text to an external model provider may count as such sharing: have this checked
before offering the connector. Their separate AI terms were not reviewed.

## Sources

Checked in December 2026:

- [API definition](https://github.com/miroapp/api-clients/blob/main/packages/generator/spec.json)
- [OAuth](https://developers.miro.com/docs/getting-started-with-oauth),
  [scopes](https://developers.miro.com/reference/scopes),
  [rate limits](https://developers.miro.com/reference/rate-limiting)
- [Domain control](https://help.miro.com/hc/en-us/articles/360034831793-Domain-control),
  [guests](https://help.miro.com/hc/en-us/articles/360021415119-Collaboration-with-Guests)

## What the tests cannot prove

The tests use answers written from the documentation; no real account was used. Unproven:

- that the token address accepts a form body, and which scopes a token answer names;
- that file addresses are on a `.miro.com` host (otherwise every file is left out);
- the exact form of `documentUrl`, and that the title of a document carries its extension;
- that a sticky note list answer carries `parent` for things in frames;
- that guests are not reached by team or organization access, as the help pages say;
- what Miro answers for a board the person may no longer open (403 and 404 are handled);
- that members of a team without an Enterprise plan cannot be read by any other call.
