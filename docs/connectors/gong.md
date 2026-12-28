# Gong Connector

Read-only sync of the call transcripts of one Gong workspace. Provider key: `gong`.

## What is synced

- One `record` per recorded call: title, date in UTC, duration, participants with their roles (call
  owner, internal or external, job title), and the transcript as speaker turns with names and times.
- The calls of the chosen workspace, for the chosen number of months.
- The link opens the call in Gong.

Never read: audio, video, media addresses, AI briefs, trackers, comments, CRM data, emails, and
meetings without a recording. Email addresses and phone numbers of participants are not put into the
document. Calls Gong marks as having no speech (`zxx`) are left out.

## Setup at Gong

A **tech admin** of the company has to do this and has to sign in; Gong has no sign-in for a single
person for these scopes.

1. Open the **Admin center**, **Settings**, **Ecosystem**, **API**
   ([direct link](https://app.gong.io/company/api)), and the tab **Integrations**. Choose
   **Create integration**.
2. Select exactly the five scopes below and add the redirect URL
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
3. Add the client ID and secret to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `gong`.
4. To offer the app to other companies it has to be published in the Gong Collective.
5. In Rudix: connect, sign in, and choose the workspace.

## Scopes

| Scope | Why |
|---|---|
| `api:calls:read:extensive` | List calls with their participants |
| `api:calls:read:transcript` | Read transcripts |
| `api:permission-profile:read` | Which profile opens whose calls |
| `api:users:read` | Active users, their managers, and the people of a profile |
| `api:workspaces:read` | The workspaces to choose from |

## Settings

| Setting | Meaning |
|---|---|
| `workspaces` | The one workspace that is read. Permission profiles belong to a workspace, so another one needs a connection of its own |
| `history_months` | 1 to 60, default 12 (under "Advanced"). Older calls are left out and removed |

## The API address

Every company has an API host of its own, which comes with the token (`api_base_url_for_customer`)
and is kept with the encrypted credential. Before each use Rudix checks it: `https`, no port, path, or user,
and either `api.gong.io` or one label below it. With anything else nothing is sent and the
connection asks to be connected again. Redirects are not followed.

## Sync and deletions

Gong has no change log.

- A **change run** lists the calls of the last 14 days and compares them with the run before. New,
  changed, and deleted calls, and calls that became private, arrive with the next run.
- When the last **full pass** is a day old, a change run asks for another one, which lists the whole
  history. So a change, deletion, or new privacy of an **older** call arrives after about a day, not
  at once.
- **A transcript appears later than its call.** Such a call is listed without a document, and its
  transcript is asked for again whenever the call is listed: in every run for 14 days, then with
  every full pass.
- When at least 20 recent calls and at least half of them are missing at once, a change run removes
  none; the full pass looks again and has a guard of its own. A chosen workspace that does not exist
  any more is an error and removes nothing.
- A changed title, time, duration, language, or list of participants means a changed document. Gong
  does not say in the list that the words of a transcript changed, so a correction that changes
  nothing else is not noticed.
- An expired page cursor costs the calls of 30 days, not the whole history.

### People who asked to be erased

When a company erases a person from outside in Gong, Gong deletes the calls with that person for
everybody. Rudix then removes them like every deleted call: recent ones with the next run, older ones
after about a day. To remove them at once, start a full sync by hand. Copies in exports or backups of
Rudix are not touched by this.

## Access

Items name groups. Who is in them is worked out in every run from the permission profiles of the
workspace, the active users, and their managers.

| Call | Who can find it |
|---|---|
| Not private | People whose profile opens **all** calls; colleagues who took part, were invited, or own the call; their managers and teams as far as a profile says so (`report-to-them`, `managers-team`, chosen team leads) |
| Private | Only the owner and colleagues who attended |
| No workspace, privacy flag, or list of participants in the answer | `unknown` (closed) |

- **People from outside never get access**, whatever address they have: only participants whom Gong
  marks as internal and who are active users of the company count.
- Closed users, and support staff of Gong who can log in to the account, are never readers.
- Narrower than in Gong, because the API does not show it: calls shared with a person, calls opened
  by a library folder or a mention in a comment, and access through CRM accounts (level `account`). These
  people do not find the call in Rudix. A colleague without a profile in the workspace, or with
  the level `none`, does not find even their own calls.
- `managers-team` counts only direct reports of the same manager.
- When profiles or users cannot be read, the groups keep their people for at most seven days and are
  then empty. New groups are empty until they were read once.
- The readers are read again together with the text, so a call that was closed in between is not
  opened to the readers from before.

The API of Gong can also list people who were given access to single calls through the API. Rudix does
not use it: it needs one more scope and leaves out calls shared in the app.

## Limits and errors

- Gong allows 3 requests a second and **10,000 a day for the whole company**, shared with every other
  integration. Rudix leaves 0.35 seconds between the requests of one step and reads up to 20 transcripts with two
  requests. 10,000 calls need about 1,100 requests the first time and about 100 for a daily
  full pass. A company that needs more has to ask Gong.
- 429 waits for `Retry-After`. 401 asks to connect again, or names a missing scope. 5xx and timeouts
  are tried again. 404 means "no such calls" only in Gong's own error format.
- An answer over 40 MB is not read; the calls in it are then asked for one by one.

## Disconnecting

Gong documents no address to give a token back. Rudix deletes its copies; an access token works for up
to a day more. To end it at once, remove the integration in the Admin center.

## Terms

The [Gong Collective Developer Terms](https://www.gong.io/gong-api-policy-terms-of-service/) say
nothing about search indexes or AI. They do forbid passing on data from Gong without consent, ask
for deletion on request, and forbid integrations meant for "data extraction" in the sense of
reverse engineering. Whoever publishes the app should have this read by a lawyer, and get a written
answer from Gong on storing and AI use of a customer's transcripts. People on a call must have been told about
the recording and its use.

## What the tests cannot prove

The tests use handwritten answers. They cannot show:

- which hosts Gong really hands out; one with more than one label before `api.gong.io` is refused;
- whether private calls and their transcripts are in the answers for an OAuth app;
- whether Gong filters web conferences by planned or by real start (its pages differ);
- how a 404 names calls that are not processed; when it names none, Rudix asks for each call alone;
- how long a page cursor lives, and how long a transcript takes;
- whether a Gong user's address was verified; Rudix trusts the addresses the company's admin keeps.

## Provider pages

Read on 2026-12-27:

- [Gong API overview](https://help.gong.io/apidocs/introduction) (hosts, limits, cursors, errors)
- [Create an OAuth app](https://help.gong.io/docs/create-an-app-for-gong)
- [List calls and their details](https://help.gong.io/apidocs/retrieve-detailed-call-data-by-various-filters),
  [List call transcripts](https://help.gong.io/apidocs/retrieve-transcripts-of-calls)
- [List users](https://help.gong.io/apidocs/list-all-users),
  [List workspaces](https://help.gong.io/apidocs/list-all-company-workspaces),
  [Permission profiles](https://help.gong.io/apidocs/list-permission-profiles-for-a-specified-workspace),
  [Users of a profile](https://help.gong.io/apidocs/list-users-with-a-specified-permission-profile),
  [Users given access to calls](https://help.gong.io/apidocs/retrieve-users-with-access-to-calls)
- [Permission settings](https://help.gong.io/docs/available-permission-settings),
  [Private calls](https://help.gong.io/docs/set-a-call-as-private),
  [Privacy issues](https://help.gong.io/docs/troubleshoot-call-privacy-issues),
  [Account-based permissions](https://help.gong.io/docs/about-account-based-permissions)
- [Delete personal data](https://help.gong.io/docs/delete-personal-data),
  [Data privacy API](https://help.gong.io/apidocs/data-privacy)
