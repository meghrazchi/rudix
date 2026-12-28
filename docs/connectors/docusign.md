# DocuSign connector

Read-only in what it does: Rudix sends only GET requests. The DocuSign permission itself is wider,
see "Scopes and why".

## What is synced

- Completed envelopes that DocuSign lists for the person who signed in. Drafts, open, declined,
  and voided envelopes are not synced.
- For each envelope one short text (subject, status, sender, dates, the parties by name and role)
  and every document as PDF, up to 50 MB (and never above `MAX_UPLOAD_SIZE_MB`).
- Not synced: the certificate of completion, form data, comments, templates, and folders. Email
  addresses of the parties are not put into the text.
- Envelopes that other people of the account sent, and that were not sent to the signed-in person,
  are not found, not even for an administrator. Connect with the person or service user that sends
  the contracts.

## Setup at DocuSign

1. In a DocuSign developer account, open
   [Apps and Keys](https://admindemo.docusign.com/authenticate?goTo=appsAndKeys), add an app, set
   "User Application" to yes, and add a secret key. Then take the app through DocuSign's
   [Go-Live](https://developers.docusign.com/platform/go-live) steps, which copy the integration key
   to the production account. Set the secret key and redirect URI of the production app.
2. The redirect URI is the one of this installation. Leave "Require Proof Key for Code Exchange
   (PKCE)" off: DocuSign's pages disagree on how the method has to be written, so Rudix does not
   send one.
3. Add the integration key and secret to `CONNECTOR_OAUTH_CLIENTS` with provider key `docusign`.
4. Connect and sign in. Nothing else has to be chosen.

Only production accounts work (`account.docusign.com`), not the developer sandbox.

| Setting (advanced) | Default | Meaning |
|---|---|---|
| `history_months` | 36 | Envelopes completed longer ago are left out, and removed once they get older |
| `account_id` | empty | For people with several accounts; empty means the default account |

## Scopes and why

| Scope | Why |
|---|---|
| `signature` | Needed for every eSignature call. DocuSign has no read-only scope: this one could also send envelopes. Rudix never does |
| `extended` | Keeps the sign-in alive. Without it the connection ends about 30 days after the sign-in |

## Hosts

The sign-in and the account lookup use `account.docusign.com`. The account's own API address comes
from `/oauth/userinfo` and is accepted only as `https://<one label>.docusign.net`, without port,
path, or user part. Redirects and next links are not followed.

## Access rules

No item is ever public. Readers of an envelope, its text, and its documents are:

- the signed-in person, because DocuSign shows them the envelope;
- the sender;
- signers, copy recipients, and certified deliveries, only when all of this holds: the signed-in
  person sent the envelope, the recipient is `completed` and was reached by email, nothing else was
  asked of them (access code, phone or identity check), they are not embedded (`clientUserId`), not a
  signing group, and the envelope says that document visibility is off.

Everybody else is left out: agents, editors, intermediaries, in-person signers, witnesses, notaries,
and all recipients of an envelope with document visibility. The access is `unknown` (closed) when
DocuSign refuses to name the recipients or nobody with an address remains.

The addresses of recipients are those the sender typed and DocuSign mailed to. DocuSign does not say
that it verified the login address of an account member; administrators control those. The API does
not tell here that a sender has left the account, so such a person stays a reader as long as they are
a member of the organization in Rudix.

## Changes

- New completed envelopes arrive with the next sync: one search by `from_date` for changed statuses.
  The time spans overlap by 30 minutes, as DocuSign recommends; envelopes already read are skipped.
- A completed envelope cannot be edited, so its documents are downloaded once.
- Deleted and purged envelopes, a new owner, and envelopes older than the chosen history are found by
  the full pass (every `CONNECTOR_SYNC_FULL_PASS_DAYS` days). An envelope the search leaves out is
  looked up by id before it is removed.
- Pages are positions in a list. When an envelope is deleted while a sync reads several pages, a new
  one can slip through; the next full pass brings it.
- Another person, account, or history makes the next run a full pass.

## Limits

- 3000 calls per hour for the whole DocuSign account, shared with the customer's other apps. Rudix
  stops when less than 5 percent is left and goes on after the reset. A refusal is honoured with the
  time DocuSign names, whether it comes as 429 or, as before the 2026 rollout, as 400.
- DocuSign flags more than one status call per envelope in 15 minutes. Rudix reads the recipients of
  an envelope once per run and remembers them for 15 minutes, in memory. Only an envelope that a
  full pass misses is looked up on its own.
- Calls: one per 20 envelopes, one per envelope (recipients), one per new document. A full pass over
  10,000 envelopes takes at least 3.5 hours of the hourly limit, the first one longer.

## What the tests cannot prove

Tests use handwritten fakes and no network. Not verified against real DocuSign: the exact fields of
real answers, above all whether `enforceSignerVisibility` is in the list (without it recipients are
left out); whether `clientUserId`, access codes, and checks are always shown to the sender; when
`folders` is empty for a deleted envelope; the link to the envelope in the web app; the sign-in with a
real app; the content of real error answers.

## Sources

Checked on 2026-12-27.

- [Search envelopes](https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/envelopes/liststatuschanges/),
  [recipients](https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/enveloperecipients/list/),
  [documents](https://developers.docusign.com/docs/esign-rest-api/reference/envelopes/envelopedocuments/get/),
  [OpenAPI description](https://github.com/docusign/OpenAPI-Specifications)
- [Rules and limits](https://developers.docusign.com/docs/esign-rest-api/esign101/rules-and-limits/),
  [resource limits](https://developers.docusign.com/platform/resource-limits/),
  [error codes](https://developers.docusign.com/docs/esign-rest-api/esign101/error-codes/),
  [new status codes](https://www.docusign.com/blog/developers/clearer-docusign-api-error-message-and-status-code-improvements)
- [Sign-in](https://developers.docusign.com/platform/auth/confidential-authcode-get-token/),
  [scopes](https://developers.docusign.com/platform/auth/reference/scopes/),
  [user info](https://developers.docusign.com/platform/auth/reference/user-info/),
  [app setup](https://developers.docusign.com/platform/configure-app/)

DocuSign documents no address that takes a token back: after a disconnect the person can withdraw the
app's consent in DocuSign. The DocuSign developer terms about storing and indexing content were not
reviewed; check them before a rollout.
