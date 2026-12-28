# Microsoft Teams Connector

Provider key `microsoft-teams`, package `microsoft_teams`. Read-only. Microsoft pages below were
checked on 2026-12-27.

## What is synced

- Posts with their replies in the chosen **standard** channels: one `thread` document per post.
- Shared files appear as name and link. The files themselves come through the SharePoint connector.
- Never read: chats, private channels, shared channels. The connector checks `membershipType` and
  reads a channel only when it is `standard`. Chat ids are refused in the settings.
- Left out: system event messages, deleted messages, messages blocked by a data loss prevention
  policy, reactions, images, cards of bots, and quoted or forwarded message previews. Replies to a
  deleted post stay, as in Teams.

## Setup

1. Register an app at **App registrations** in the
   [Microsoft Entra admin center](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade)
   ([guide](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app)).
   Choose accounts in any organizational directory: the sign-in uses the `organizations` address,
   which a single-tenant app does not accept. Add the Rudix connector callback as a Web redirect URI.
2. Add the delegated Microsoft Graph permissions below and grant admin consent.
3. Put the client id and secret in `CONNECTOR_OAUTH_CLIENTS` with provider key `microsoft-teams`.
4. Connect with an account that is a member of every team to be synced.

| Delegated scope | Used for | Admin consent |
|---|---|---|
| `ChannelMessage.Read.All` | [Posts](https://learn.microsoft.com/en-us/graph/api/channel-list-messages?view=graph-rest-1.0), replies, delta | **Yes** |
| `TeamMember.Read.All` | [Team members](https://learn.microsoft.com/en-us/graph/api/team-list-members?view=graph-rest-1.0) | **Yes** |
| `Team.ReadBasic.All` | [Teams to choose from](https://learn.microsoft.com/en-us/graph/api/user-list-joinedteams?view=graph-rest-1.0) | No |
| `Channel.ReadBasic.All` | [Channel list and type](https://learn.microsoft.com/en-us/graph/api/channel-list?view=graph-rest-1.0) | No |
| `User.Read` | [The tenant's id and verified domains](https://learn.microsoft.com/en-us/graph/api/organization-list?view=graph-rest-1.0) | No |
| `offline_access` | Refresh token | No |

Consent facts: [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference).
Consent per team (`ChannelMessage.Read.Group`) exists only for
[app-only access](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/rsc/resource-specific-consent),
which this version does not use.

| Setting | Asked | Default | Meaning |
|---|---|---|---|
| `channel_ids` | Picked from a list after signing in | none | Up to 100 standard channels of the signed-in person's teams, stored as `<team id>/<channel id>`. Without a choice nothing is synced |
| `history_months` | Advanced | 12 | Threads without activity in this many months are left out, 1 to 120 |

## Changes

- The full pass uses the message list with replies, so it also reaches messages older than the
  delta query does. At the end of each channel it reads the newest threads again, so a thread that
  moved to the top during the pass is not missed.
- A delta run asks the delta query, then reads the list of recently active threads down to the last
  run. A reply, an edit, or a deletion therefore updates the thread even if the delta query does not
  report replies. A thread with nothing readable left is removed.
- When Graph lost the delta position (410, `syncStateNotFound`, or a rejected token), the same run
  still reads everything active since the last run from the list. Then it asks for a full pass.
- Other channels, or a break of 210 days or more, lead to a full pass at once.

Only a full pass finds messages that Microsoft removed completely (for example by a retention
policy), threads that grew older than the history window, and threads of a deselected channel. It
runs after a change of the settings and every `CONNECTOR_SYNC_FULL_PASS_DAYS` days.

A chosen channel that was deleted or is no longer readable stops the run and asks the admin to
choose the channels again.

## Access

- Every thread is `restricted` to its team, sent as a group. This includes public teams: people
  outside the team would have to join first, and Rudix users may not belong to the tenant.
  `public()` is never used.
- A member's email is sent only when the member is not a guest, belongs to the signed-in tenant,
  and the address is in a domain the tenant has verified.
- **Guests get no email and so no access** unless they link their account
  (Profile, Linked accounts). The directory address of
  a guest is what somebody typed in the invitation; it is
  [not kept in step](https://learn.microsoft.com/en-us/entra/external-id/user-properties) with the
  guest's real address, and Graph does not say that the guest owns it.
- Linking signs in at the tenant of the connection and asks only for `User.Read`. A guest is linked with
  the id they have in that tenant. Where a tenant lets only admins consent, an admin has to allow it.
- A deleted team has no members. A team that cannot be read is left out, so its stored members
  stay; the access report shows how old they are.
- A change of members needs no change of items: members are read at the end of every run.

## Limits

[Microsoft's limits](https://learn.microsoft.com/en-us/graph/throttling-limits#microsoft-teams-service-limits):
one message list call per second per channel and 20 per second per app and tenant. 429 waits as
long as Graph asks. Only the global Microsoft cloud is supported.

## Billing and protected APIs

- **Not billed.** Microsoft states that since August 25, 2025 the Teams APIs are
  [no longer metered](https://learn.microsoft.com/en-us/graph/metered-api-list) and need no billing
  setup ([announcement MC1122144](https://mc.merill.net/message/MC1122144), an archive copy).
- **Not protected for this use.** Microsoft ties the protected status to
  [access without a user](https://learn.microsoft.com/en-us/microsoftteams/export-teams-content).
  This connector acts for a signed-in person.
- **Conflicts and gaps in the sources.** Older texts still describe payment models. The page that
  listed them, `graph/teams-licenses`, now redirects to the Graph start page, and
  `graph/teams-protected-apis` answers 404. The
  [delta reference page](https://learn.microsoft.com/en-us/graph/api/chatmessage-delta?view=graph-rest-1.0)
  now describes only chats and says delegated access is not supported; the channel version, with
  delegated `ChannelMessage.Read.All`, is still listed in the
  [PowerShell reference](https://learn.microsoft.com/en-us/powershell/module/microsoft.graph.teams/get-mgteamchannelmessagedelta).
  Check the channel delta call with a test tenant before launch. If it answers 400 or 410, the
  connector works from the list instead. A 403 stops the run.

## What the tests cannot prove

All answers in the tests are handwritten. A trial tenant must show: sign-in and consent, that the
channel delta call works with delegated access and reports replies or deletions, that the list is
ordered as documented, that deleted messages stay in it, and real throttling.
