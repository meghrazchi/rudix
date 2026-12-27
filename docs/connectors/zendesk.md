# Zendesk connector

Provider key `zendesk`. Read only: every request is a `GET` to
`https://<subdomain>.zendesk.com`.

## What is synced

| Zendesk | Rudix item | Text |
|---|---|---|
| Help Center article (published) | `wiki_page` `article:<id>` | Title and body |
| Ticket (solved and closed by default) | `issue` `ticket:<id>` | Subject, chosen fields, comments |

Not synced: drafts, archived articles, attachments, community posts, other translations than
the one the article list returns, side conversations.

## Why no incremental export

Zendesk [ends the Incremental APIs for third-party integrations](https://support.zendesk.com/hc/en-us/articles/11275429993498)
(rollout from 2026-12-02, completion 2027-01-19). The connector uses the replacements:

- Articles: [list articles](https://developer.zendesk.com/api-reference/help_center/help-center-api/articles/)
  on every run. Ids that disappear (deleted, archived, unpublished) are removed. A run that
  cannot finish the listing removes nothing.
- Tickets: [search export](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/)
  by update time (it includes archived tickets), with a 15 minute overlap. The full pass asks
  one 30-day window at a time. A search cursor expires after an hour; the window then restarts.
- Deleted tickets: [list deleted tickets](https://developer.zendesk.com/api-reference/ticketing/tickets/tickets/#list-deleted-tickets).

## Setup at Zendesk

1. In Admin Center, open Apps and integrations, APIs,
   [OAuth clients](https://support.zendesk.com/hc/en-us/articles/4408845965210), and add a
   confidential client with the Rudix redirect URL and the scope `read`.
2. Put its id and secret into `CONNECTOR_OAUTH_CLIENTS` for `zendesk`.
3. Connect with an admin account, giving the subdomain (`acme` for `acme.zendesk.com`).

Such a client works for one Zendesk account. A Rudix deployment that serves several accounts
needs a global OAuth client, which Zendesk has to approve.

**Scope.** `read`: search export requires it
([reference](https://developer.zendesk.com/api-reference/ticketing/ticket-management/search/#export-search-results));
`tickets:read` and `hc:read` alone are not enough. It grants no write access.
See also [grant type tokens](https://developer.zendesk.com/api-reference/ticketing/oauth/grant_type_tokens/).

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `subdomain` | required | One lowercase host label |
| `include_articles` | on | Help Center articles |
| `include_tickets` | on | Tickets |
| `include_all_ticket_statuses` | off | Also unsolved tickets |
| `include_internal_notes` | off | Internal notes in the ticket text |
| `ticket_group_ids` | all | Only these ticket groups |
| `brand_ids` | all | Only tickets of these brands |
| `history_months` | 24 | Tickets updated in this span (30-day months) |
| `ticket_fields` | status, priority, type, tags | Also `created` |
| `custom_field_ids` | none | Custom ticket fields in the text |

A changed filter or note setting reaches unchanged tickets only with a full pass.

**Internal notes.** Ticket readers are agents only, so the notes are never meant for end
users. They are still off by default: they often hold the most sensitive remarks, and an
admin should switch them on knowingly.

## Access

End users of the help desk are never readers and are never matched to Rudix users. A person's
email is given only when it is their primary identity and Zendesk verified it
(`full`, `sso`, or `embed`).

Articles ([user segments](https://developer.zendesk.com/api-reference/help_center/help-center-api/user_segments/),
[view permissions](https://support.zendesk.com/hc/en-us/articles/4408824005914)):

| Article | Access |
|---|---|
| `user_segment_id` is `null` (everyone) | `public_in_source` |
| One or more segments | `restricted` to `segment:<id>` groups |
| No segment information | `unknown` |

A segment's people are the agents and admins who meet all its filled criteria (tags,
organizations, groups), or were added by hand. A signed-in segment without criteria holds all
staff. Knowledge admins outside a segment are left out. Permission groups decide who edits and
are not used.

Tickets are `restricted` to `ticket-group:<id>` (or `ticket-group:none`) and the assigned
agent ([private groups](https://support.zendesk.com/hc/en-us/articles/4767122732058),
[custom roles](https://developer.zendesk.com/api-reference/ticketing/account-configuration/custom_roles/)):

- Admins read every group.
- Members read their group unless restricted to assigned tickets.
- Public groups are also read by unrestricted agents; tickets without a group likewise.
- Private groups are read by members and admins only.
- The stricter of `ticket_restriction` and the custom role applies. Brand or selected-group
  limits of a role give no group access.
- Followers, CCs, and team leaders outside a private group are left out.

Group membership and segment changes reach Rudix through `fetch_group_members`. A change of a
ticket's group updates the ticket. An article's segment change is reported on the next run.

## Limits

- 429 is retried after `Retry-After`
  ([rate limits](https://developer.zendesk.com/api-reference/introduction/rate-limits/)):
  search export 100 a minute, deleted tickets 10 a minute.
- Each ticket costs at least one comment request; ticket pages hold 25.
- 1000 comments per ticket, 1,000,000 characters per item, 20 MB per answer, 50,000 articles.

## Deletions that a delta can miss

A full pass is needed to remove:

- tickets deleted after they were archived, or permanently deleted before the next run
  (the deleted list excludes them);
- tickets deleted more than 30 days before the next run.

Revocation at Zendesk is not automatic: disconnecting does not delete the token there. Delete
it in Admin Center.

## What the tests cannot prove

The tests use handwritten answers. Not verified against a live account: that the search
accepts both `updated>` and `updated<`; that a comment redaction changes the ticket's update
time; that identities are side-loaded on user lists (without them nobody is matched by email);
how an expired search cursor is answered (assumed 400 or 422); that `ticket_restriction` and
custom roles behave as documented.

## Terms

Use of the API is under the
[Zendesk developer terms](https://www.zendesk.com/company/agreements-and-terms/zendesk-developer-terms/).
