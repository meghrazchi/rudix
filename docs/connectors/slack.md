# Slack Knowledge Connector

Reads chosen Slack channels into Rudix. It is separate from the Slack chat bot
(`docs/20_COLLABORATION_BOT_INTEGRATION.md`): another Slack app, other scopes, other code.

## Read this first: Slack's terms

Checked on 2026-12-27. This is a reading of the terms, not legal advice. **Do not offer this
connector to customers before legal has approved it, or Slack has agreed in writing.**

- **Selling it needs an agreement with Slack.** The
  [API terms](https://slack.com/terms-of-service/api) (effective 2025-10-10) forbid commercial
  distribution without the Slack Marketplace or a partner agreement. This also covers "a custom
  Application or Application template that connects to other products", so a customer's own app
  made from the manifest below does not avoid the rule when Rudix is a paid product. The only
  exception is an app whose connected products "were created for use only by a single third
  party". A company that runs Rudix for itself with its own app is in a different position.
- **Storing messages is not forbidden in general, but it is limited.** An app offered to other
  organizations needs their explicit authorization to process and store API data, must keep
  the minimum, must not use it to train a large language model, must not use one
  organization's data for another, and must not "bulk export Slack message and file data"
  without an additional agreement. A synced copy of channel history can be read as such an
  export.
- **Persistent copies and indexes are clearly forbidden** for third-party apps that use the
  Data Access API or the Real-Time Search API. This connector uses neither.
- **The Marketplace is an unlikely way out.** Its
  [guidelines](https://docs.slack.dev/slack-marketplace/slack-marketplace-app-guidelines-and-requirements)
  call apps that export or back up message data unsuitable, and tell AI apps not to store
  Slack data.
- **Deletion:** the [developer policy](https://docs.slack.dev/developer-policy) wants all data
  deleted within 14 business days after a customer removes the app.
- **No access around Slack:** the API terms forbid showing private channel data to a user
  without access. See "Who can find what" below; it only holds while Rudix enforces item access.

## What is synced

| Slack | Rudix |
|---|---|
| A thread | One `thread` document: first message and all replies |
| Messages without replies | One `thread` document per channel and UTC day |
| PDF, Word (docx), CSV, JSON, and text files hosted by Slack | One `attachment` per channel and file |

Never synced: direct messages and group direct messages, messages of bots and apps, joins and
other system messages, files stored outside Slack, and channels nobody chose. Names of authors
are part of the text; reactions are not.

## Setup

1. Open <https://api.slack.com/apps>, choose **Create New App**, then **From a manifest**, and
   pick the workspace.
2. Paste the manifest below with your own Rudix address. Create the app.
3. Give the client id and secret (**Basic Information**, **App Credentials**) to Rudix. Today
   this is one entry with `provider_key` `slack` in `CONNECTOR_OAUTH_CLIENTS` for the whole
   deployment.
4. For private channels only: add the two `groups` scopes and choose **Install to Workspace** on
   the app page first. Slack adds the scopes of all installs to the same token. Rudix itself
   asks only for the public scopes.
5. In Slack, invite the app to every channel that Rudix may read: `/invite @Rudix Knowledge`.
6. Connect Slack in Rudix and choose the channels. Channels without the app are shown, but
   cannot be chosen yet.

```json
{
  "_metadata": {"major_version": 2, "minor_version": 1},
  "display_information": {
    "name": "Rudix Knowledge",
    "description": "Lets Rudix answer questions from the channels you choose. Read only."
  },
  "features": {
    "bot_user": {"display_name": "Rudix Knowledge", "always_online": false}
  },
  "oauth_config": {
    "redirect_urls": ["https://YOUR-RUDIX-API/api/v1/connectors/oauth/callback"],
    "scopes": {
      "bot": [
        "channels:read",
        "channels:history",
        "users:read",
        "users:read.email",
        "files:read"
      ],
      "user": ["openid"]
    }
  },
  "settings": {
    "org_deploy_enabled": false,
    "socket_mode_enabled": false,
    "token_rotation_enabled": false
  }
}
```

Add `"groups:read"` and `"groups:history"` to `bot` only when private channels are wanted. Add
no other scopes: Rudix refuses a sign-in that can do more than the table says.
Install the app in one workspace; installs for a whole Enterprise organization are refused.

| Scope | Why | Required |
|---|---|---|
| `channels:read` | List public channels and their members | Yes |
| `channels:history` | Read messages of public channels the app was invited to | Yes |
| `users:read` | Names of authors; who is a member or a guest | Yes |
| `users:read.email` | Match people to Rudix accounts. Without it nobody gets access | Yes |
| `files:read` | Download shared files | Yes |
| `groups:read`, `groups:history` | The same for private channels | For private channels |
| `openid` (user scope) | A member links their own account with "Sign in with Slack" | For linking |

## Settings

| Setting | Step | Default | Meaning |
|---|---|---|---|
| `channel_ids` | Choose | none | Channels to sync. Nothing is synced without a choice |
| `include_private_channels` | Advanced | off | Offer private channels and read the chosen ones |
| `history_months` | Advanced | 12 | How far back messages are read (1 to 60) |

## Who can find what

Every document names its channel as a group; the people of the group are read again at the end
of each run.

| Channel | Readers |
|---|---|
| Private | Its members |
| Public | All full members of the workspace, and guests who are in the channel |
| Turned private while the option is off, deleted, or no longer visible to the app | Nobody |

- Public channels are not marked "open to everybody in Rudix": a guest, or a Rudix user without
  a Slack account, must not see them.
- One group per channel, also for public ones, so a channel that turns private closes all of
  its documents at once, including old ones.
- **Slack Connect:** people of other organizations never become readers, even with a matching
  address. A person counts only when Slack lists them in the connected workspace. Their
  messages in a chosen channel are synced, with their user id when Slack does not list a name.
- Deactivated people, bots, and people who never signed in are left out. An address is used
  only when Slack marks it as confirmed. Others can link their account (Profile, Linked accounts);
  the sign-in must be for the connected workspace.
- When Slack cannot be asked, the stored readers stay as they were until the next run. No item is `unknown`:
  items exist only for channels whose type and id Slack returned, and an unclear type counts
  as private.

## Changes and deletions

- A change run reads the 7 days before the last run again, with every thread that **started**
  in them. It finds new messages, edits, deletions, and new replies there.
- When at least 20 documents of a channel and at least half of them are missing at once, a change run removes none
  and a full pass follows, which checks twice before it removes that much.
- Changes to older threads and messages are found by the full pass, which runs every
  `CONNECTOR_SYNC_FULL_PASS_DAYS` days and after a change of settings. A full pass also removes
  what is older than the history setting, and channels that are no longer chosen.
- Active threads are not held back, so no reply can be missed. Today's documents change with
  each run that finds something new.
- A chosen channel that is deleted, turned private while the option is off, or lost the app is
  left out, and its documents are removed. The other channels go on. The log names the channel id.
- Any other refusal or an incomplete answer stops the run, because a partial full pass would
  delete documents.

## Limits

| Slack app | `conversations.history` and `.replies` |
|---|---|
| Internal app of the customer, or Marketplace app | 50 or more calls a minute, up to 999 messages |
| Commercially distributed, not in the Marketplace | 1 call a minute, 15 messages |

One Slack call is one step that can be stored, so both work. At 1 call a minute, each thread
takes a minute or more: 1000 threads take about 17 hours, and a change run over a busy week can
take longer than its schedule. Whether Slack treats an app made from this manifest as internal
depends on the terms above. Files over `MAX_UPLOAD_SIZE_MB` are left out.

Message text is never stored in the sync cursor. It waits in the memory of the worker while a
long thread or day is read, kept apart per connection; after a restart that thread or day is
read again.

## What the tests do not prove

They use a fake Slack without a network. A trial with a test workspace has to confirm:

- sign-in, and that scopes of an earlier install stay on the token;
- that Slack returns `is_email_confirmed` for bot tokens (without it nobody is matched);
- how members of Slack Connect and Enterprise Grid workspaces look in `users.list`;
- that files of private channels are listed under `groups` in `files.info`;
- real limits, and the error Slack gives for a page size above 15.

## Sources

[conversations.history](https://docs.slack.dev/reference/methods/conversations.history),
[conversations.replies](https://docs.slack.dev/reference/methods/conversations.replies),
[conversations.info](https://docs.slack.dev/reference/methods/conversations.info),
[conversations.list](https://docs.slack.dev/reference/methods/conversations.list),
[conversations.members](https://docs.slack.dev/reference/methods/conversations.members),
[users.list](https://docs.slack.dev/reference/methods/users.list),
[user object](https://docs.slack.dev/reference/objects/user-object),
[Slack Connect](https://docs.slack.dev/apis/slack-connect/),
[files](https://docs.slack.dev/messaging/working-with-files),
[file object](https://docs.slack.dev/reference/objects/file-object),
[message text](https://docs.slack.dev/messaging/formatting-message-text),
[OAuth](https://docs.slack.dev/authentication/installing-with-oauth),
[manifest](https://docs.slack.dev/reference/app-manifest),
[rate limits](https://docs.slack.dev/apis/web-api/rate-limits),
[limits for unlisted apps](https://docs.slack.dev/changelog/2025/05/29/rate-limit-changes-for-non-marketplace-apps).
