# Zoom Connector

Read-only sync of the meeting transcripts of one person's cloud recordings. Provider key: `zoom`.

## What is synced

- One `record` per recorded meeting or webinar that has a finished transcript: title, start time in
  UTC, and the words with speaker names and times. A recording in several parts becomes one document
  with one section per part.
- Only recordings of the person who signs in, for the chosen number of months. A colleague's
  recordings need a connection of their own.
- The link goes to the recording at Zoom, without its passcode.

Never read: video, audio, in-meeting chat, closed captions, AI summaries, recordings in the trash, and
"My Notes" recordings. A recording without a transcript does not appear. Transcripts exist only when
**Audio transcript** is on in the cloud recording settings of a paid Zoom plan.

## Setup at Zoom

1. Open the [Zoom App Marketplace](https://marketplace.zoom.us/), choose **Developer**, **Develop**,
   **Build an app**, and create a **General app**.
2. Under **Select how the app is managed** choose **User-managed**. An admin-managed app offers only
   `:admin` scopes, which open every recording of the account; Rudix does not ask for them.
3. Add the redirect URL `https://<your-domain>/api/v1/connectors/oauth/callback`, also to the OAuth
   allow list.
4. Under **Scopes** add exactly the three scopes below. Rudix refuses a sign-in with more scopes.
5. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `zoom`.
6. Before publishing, an app works only for users of the account that made it. Other customers need
   the app published, with Zoom's review, or an app of their own. An account
   admin may have to pre-approve the app before people can add it.

## Scopes

| Scope | Why |
|---|---|
| `user:read:user` | Who is connected, their address, and whether Zoom verified it |
| `cloud_recording:read:list_user_recordings` | List the person's recordings |
| `cloud_recording:read:list_recording_files` | A fresh download address for one transcript |

These are granular scopes, which every new app has. Older apps with classic scopes do not fit.

## Settings

| Setting | Meaning |
|---|---|
| `history_months` | 1 to 60, default 12 (under "Advanced"). Older transcripts are left out, and removed from Rudix when they get older than this |

There is nothing to pick: signing in is the whole setup.

## Sync and deletions

- Zoom has no change log for recordings. Every run lists the whole history in ranges of 28 days
  (a range may be a month at most), 14 requests for a year, and downloads only what changed.
- A new title, start time, part, or file size means a changed document. Zoom gives no checksum, so a
  correction of a transcript that keeps the exact file size is not noticed.
- The cursor holds the ids of the meetings of the last run. A meeting that is gone (deleted, in the
  trash, transcript deleted, too old) is removed with the **next** run. Above 3000 meetings this list
  is not kept, and every second run is a full pass that removes them.
- When at least 20 meetings and at least half of them are missing at once, a change run removes none
  and a full pass follows, which checks twice before it removes that much.
- A page token works for 15 minutes. After a longer pause the 28 days are listed again.
- After signing in with another Zoom account, the recordings of the first account are removed.

## Access

| Recording | Access |
|---|---|
| The connected person is its host and their account is active | `restricted` to that person |
| Another host, no host given, or an account that is not active | `unknown` (closed) |

- **People a recording is shared with are not known to Rudix.** The API shows only link settings
  (`share_recording`: publicly, internally, none; passcode; sign-in required), never a list of
  people. A link is not a list of readers, so it opens nothing here. The access is therefore
  narrower than at Zoom, never wider.
- People who registered for an on-demand recording are not used: they typed their address, nobody
  verified it. Participants are not used either: being in a meeting gives no right to its recording.
- The address of the host is used only when Zoom marks the account as verified. Otherwise nobody
  matches.
- Every run reports the access of every recording, so a change arrives with the next run.

## Limits and errors

- 429 waits for `Retry-After`, in seconds or as the ISO time of the daily limit. 401 and the error
  codes 124 and 4700 ask to connect again, 4711 names a missing scope, 5xx and timeouts are tried
  again.
- Zoom redirects downloads between its hosts and wants the token there too. The token is sent only to
  `https` addresses of `zoom.us` and hosts below it; any other address is refused.
- A transcript that is refused, larger than 20 MB, or not WebVTT is left out, and the run goes on.
- Zoom for Government (`zoomgov.com`) and on-premise recordings are not supported.

## Disconnecting

Rudix gives the access token back to Zoom (`POST https://zoom.us/oauth/revoke`) and deletes its own
copies of both tokens. Zoom documents this for access tokens only and does not say whether the refresh
token ends with it. To be sure, also remove the app under **Added Apps** in the Zoom App Marketplace.

## Not included: Zoom Canvas (Docs) and My Notes

Zoom has public APIs for both. They are left out on purpose: each needs further scopes, personal notes
are private by nature, and Canvas files have readers and shared folders of their own. That is a
separate connector, not a setting of this one.

## What the tests cannot prove

The tests use handwritten answers. They cannot show:

- whether Zoom sends `verified: 1` for people who sign in through SSO or Google; if not, their
  transcripts stay closed to everybody;
- whether Zoom changes `file_size` with every correction of a transcript;
- the hosts and number of redirects of real downloads, and what a refused download looks like;
- the exact answer to an expired page token (HTTP 400 with code 300 is known from reports of
  developers, not from the reference);
- how long Zoom takes until a transcript is listed.

## Provider pages

Read on 2026-12-27:

- [Meetings API](https://developers.zoom.us/docs/api/meetings/): List all recordings, Get meeting
  recordings, Get meeting recording settings, List recording registrants
- [Users API](https://developers.zoom.us/docs/api/users/): Get a user
- [Using Zoom APIs](https://developers.zoom.us/docs/api/using-zoom-apis/) (hosts, double encoding,
  download addresses), [Pagination](https://developers.zoom.us/docs/api/pagination/),
  [Rate limits](https://developers.zoom.us/docs/api/rate-limits/),
  [Error codes](https://developers.zoom.us/docs/api/errors/)
- [OAuth](https://developers.zoom.us/docs/integrations/oauth/),
  [Scopes](https://developers.zoom.us/docs/integrations/oauth-scopes-overview/),
  [Create an OAuth app](https://developers.zoom.us/docs/integrations/create/)
- [Canvas API](https://developers.zoom.us/docs/api/canvas/),
  [My Notes API](https://developers.zoom.us/docs/api/my-notes/)
- Developer forum:
  [expired page token](https://devforum.zoom.us/t/code-300-message-the-next-page-token-is-invalid-or-expired/79029),
  [token on redirected downloads](https://devforum.zoom.us/t/issue-with-downloading-meeting-recording-transcript/135084)
