# Canva Connector

Read-only sync of the designs in chosen Canva folders, through the
[Canva Connect REST API](https://www.canva.dev/docs/connect/). Provider key: `canva`.

**Clear the terms before offering it.** See [Canva's terms](#canvas-terms) below.

## What is synced

- One document (`cloud_file`) per design in the chosen folders and their subfolders: the design
  exported as PDF, so the text of all pages goes through the normal PDF extraction. Designs that
  offer no PDF but a CSV export (tabular designs) are read as CSV, one block per sheet.
- The design title, as the document name.

Not synced:

- **Comments.** The Connect API has no call that lists the comment threads of a design. A thread
  can only be read when its id is already known, and the comment APIs are preview APIs, which a
  public integration may not use.
- Images and videos in folders (only designs are listed), brand templates, and the Uploads assets.
- Designs that offer neither PDF nor CSV, designs whose export Canva refuses
  (`license_required`, `approval_required`, or no permission), and exports larger than the
  file size limit. A design that could be read before and is now refused or too large keeps its
  last text. An export that fails at Canva (`internal_failure`) is tried again later.

## Setup at Canva

1. Open [Your apps](https://www.canva.com/developers/apps) and create an integration. A
   **private** integration (restricted to your team) needs a Canva Enterprise plan. A **public**
   one must pass Canva's review before other people can use it
   ([creating integrations](https://www.canva.dev/docs/connect/creating-integrations/)).
2. Under **Scopes**, select `design:content` read and `folder` read.
3. Add the redirect URL `https://<your-domain>/api/v1/connectors/oauth/callback`.
4. Generate a client secret and add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key`
   `canva`.
5. Sign in as a person who can open the folders to sync, and choose the folders.

The sign-in uses the authorization code flow with PKCE. Access tokens last about four hours and
each refresh token works once
([authentication](https://www.canva.dev/docs/connect/authentication/)).

## Scopes

| Scope | Why |
|---|---|
| `folder:read` | List folders and the designs in them |
| `design:content:read` | List export formats and export designs |

`GET /v1/users/me`, which names the signed-in person and team, needs no scope.

## Settings

| Setting | Meaning |
|---|---|
| `folder_ids` | Folders, with their subfolders. The list offers "All projects" and the top folders. Paste a folder link into the search box for another one, such as a folder shared with you |
| `max_file_size_mb` | Advanced. Default 25, at most 50. Larger exports are left out |

## Sync, changes, and deletions

Canva has no change feed, so every run lists the chosen folders again. Only new designs and
designs whose `updated_at` changed are exported. A renamed or moved design is updated without a
new export. A design that left the chosen folders (deleted, moved out, or not shared any more)
is removed. A chosen folder that cannot be opened fails the run and removes nothing. When at
least 20 designs and half of all are missing at once, the delta removes nothing and asks for a
full pass, which the engine's delete guard checks.

A full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days) tries the designs without a document
again, which uses export quota.

## Access

The Connect API does not say who may open a design or a folder, and has no permission call.
Every item is therefore `unknown`, which is closed: nobody finds it in Rudix until an
administrator decides who may read the source. Account linking is not offered, because there
is no reader list to match.

## Limits

- [Export quotas](https://www.canva.dev/docs/apps/rest-apis/reference/exports/create-design-export-job/):
  20 requests a minute and 75 per 5 minutes and **500 a day per person**; per app 750 per
  5 minutes and 5,000 a day; 75 per 5 minutes per design. A first sync of 2,000 designs takes
  at least four days: runs wait and continue later.
- Folder listing: 100 requests a minute per person, 100 entries per page.
- One connection reads at most 5,000 designs and 2,000 folders. Choose fewer folders, or use
  more connections.
- Export links are valid for 24 hours and are used at once. They are followed only to
  `https://export-download.canva.com`, without the token and without redirects.

## Canva's terms

This is not legal advice. Read the current texts before offering the connector.

- [Restricted uses](https://www.canva.dev/docs/apps/restricted-uses/) (version 1.0, dated
  6 November 2026, part of the developer terms) forbids using Canva content or the API to
  "train, fine-tune, distil, evaluate or improve any machine-learning model" without Canva's
  written permission. It also forbids bulk exporting of Canva content and user data beyond what
  the API expressly permits, and using a connector to exfiltrate data from a Canva account.
  Rudix must not use synced Canva content for model training or for evaluation datasets.
- The [API and App Developer Terms](https://www.canva.com/policies/canva-developer-terms/)
  restrict AI training with Canva data in a similar way. Search summaries show an exception for
  training needed to serve one end user with a model used only for that user. They also ask for
  a privacy policy, consent, security measures, no sale or marketing use of the data, and breach
  reports to Canva within 48 hours.
- No clause was found that expressly allows or forbids storing and indexing exported designs for
  search and question answering. Ask Canva in writing.

## What the tests cannot prove

Tests use a simulated service and hand-written answers, never a real account. They cannot show
how good the text of a real PDF export is, which designs a real account refuses to export, how
fast large exports finish, or what Canva answers when a quota ends.

## Not verified

- The full developer terms: `canva.com` refuses automated reading, so only search summaries
  were seen.
- The wait header of a 429 answer. None is documented. A `Retry-After` header is followed when
  sent, else the connector waits 1 minute, 5 minutes for exports, and 1 hour for
  `quota_exceeded` and for a message that names a daily limit. Canva gives the limits of
  5 minutes and of a day the same code (`too_many_requests`); only the message differs.
- Whether a design in the trash disappears from its folder listing at once.
- Whether folder listings include every design that others shared into a folder.
- The form of the links in the browser (`/folder/<id>` for pasting, `/design/<id>` as the
  source link). The links in API answers are personal and run out, so they are not stored.
- The download host: `export-download.canva.com` comes from Canva's example answers. Another
  host would be refused.

## Provider pages

- [OpenAPI description](https://www.canva.dev/sources/connect/api/latest/api.yml) (folders,
  exports, comments, users, limits)
- [Export a design](https://www.canva.dev/docs/apps/rest-apis/reference/exports/create-design-export-job/),
  [requests and responses](https://www.canva.dev/docs/apps/rest-apis/requests-responses/)
- [Authentication](https://www.canva.dev/docs/connect/authentication/),
  [creating integrations](https://www.canva.dev/docs/connect/creating-integrations/)
- [Restricted uses](https://www.canva.dev/docs/apps/restricted-uses/)
