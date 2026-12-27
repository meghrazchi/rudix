# HubSpot connector

Read-only. Provider key `hubspot`, package `backend/app/domains/connectors/providers/hubspot/`.

## What is synced

| Object | Item type | Default properties in the text |
|---|---|---|
| Companies | `record` | name, domain, industry, city, country, lifecycle stage, description, owner |
| Deals | `record` | name, pipeline, stage, amount, close date, type, description, owner |
| Tickets | `issue` | subject, content, pipeline, status, priority, category, owner |

Each property appears under its HubSpot label, with option labels instead of internal values.
The notes of a record are part of its text (the newest 500, each up to 20,000 characters).

Not synced:

- **Contacts.** They are personal data and there is no option to add them. Note texts,
  ticket contents, and descriptions are free text and can still name people.
- **Knowledge base articles.** HubSpot's article API exists only as a beta
  (`/cms/knowledge-base/2027-03-beta/articles`) that is "subject to change".
- Emails, calls, meetings, tasks, attachments, custom objects, sensitive properties.

## Setup at HubSpot

1. Create an app with OAuth authentication
   ([working with OAuth](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth)).
2. Add the Rudix redirect URL (`https` outside local development).
3. Select the scopes below, then put the client id and secret into the Rudix connector OAuth
   client settings for `hubspot`.
4. A HubSpot super admin should connect the source, so that users and notes can be read.

## Scopes

| Scope | Why | Requested |
|---|---|---|
| `oauth` | Needed by every HubSpot app | always |
| `crm.objects.companies.read` | Companies | by default |
| `crm.objects.deals.read` | Deals | by default |
| `crm.objects.tickets.read` | Tickets | by default |
| `crm.objects.owners.read` | Owner names. Without it the text has no owner | by default |
| `crm.objects.users.read` | Who is a super admin and still active. Without it nobody can read the records | by default |
| `tickets` | Older apps that have no granular ticket scope | only if added |
| `settings.users.read` | Fallback if the user list is refused | only if added |
| `crm.objects.contacts.read` | Fallback if HubSpot refuses notes. It also allows reading contacts, which Rudix never does | only if added |

The API reference accepts many scopes for the notes calls, including the object scopes above,
but community reports say notes can need `crm.objects.contacts.read`. If a sync stops with
"refused access", add that scope or turn **Include notes** off.

## Settings

Nothing has to be filled in: sign in, and everything below has a default.

| Setting | Meaning | Default |
|---|---|---|
| `objects` | `companies`, `deals`, `tickets` | all three |
| `history_months` | Only records changed in this many months (30 days each). 0 means all | 0 |
| `include_notes` | Add the notes of each record | on |
| `company_properties`, `deal_properties`, `ticket_properties` | Extra internal property names. A name that is not in the account's non-sensitive property list stops the sync | none |

After a settings change the next run is a full pass.

## Who can read a record

HubSpot lets each user see all records, their team's records, only their own, or none
([user permissions guide](https://knowledge.hubspot.com/user-management/hubspot-user-permissions-guide)).
Which of these a user has **cannot be read through the API**: the
[user provisioning API](https://developers.hubspot.com/docs/api-reference/latest/account/settings/user-provisioning/guide)
returns permission set ids, teams, and `superAdmin`, but not what a permission set allows.
So an owner or team member might have no view permission at all.

- Every record is `restricted` to one group, `super_admins`.
- Members are users with `superAdmin` whose user record says they are not deactivated. A user
  whose status is not reported gets no access.
- **Everybody who is not a HubSpot super admin gets no access**, including record owners. No
  record is ever public. No item is reported as `unknown`: the one group is known, everything
  beyond it is closed.
- A change of admins is applied at the end of the next sync run and touches no item. If the
  user list is refused (403) the group is emptied. If it fails for a passing reason, the
  stored members stay until a later run.
- Rudix matches readers by email address and enforces this list for new HubSpot connections.

## Changes and deletions

- **Edits:** records changed since the last run, with a 10 minute overlap because search is
  eventually consistent.
- **Notes:** a new or edited note re-reads the records it belongs to.
- **Archived records:** removed. Each run reads the archived lists, because search does not
  return archived records.
- **Merged records:** the ids in `hs_merged_object_ids` of a changed record are removed.
- **Only found by a full pass** (which Rudix also runs on a schedule): records deleted permanently (for example a privacy
  deletion), records that fell out of the history window, and possibly **deleted notes**.
  A deleted note is noticed only if HubSpot still returns its links in the archived list, or
  the record itself changes.

## Paging and limits

- Search has a cap of 10,000 results per query and allows 5 requests a second
  ([search guide](https://developers.hubspot.com/docs/api-reference/latest/crm/search-the-crm)).
  The connector never pages by offset: it sorts by `hs_object_id` and asks for ids above the
  last one, so the cap is never reached. Search only returns ids, the values come from batch
  reads.
- OAuth apps may send 110 requests in 10 seconds per account, and OAuth answers carry no daily
  headers ([usage guidelines](https://developers.hubspot.com/docs/developer-tooling/platform/usage-guidelines)).
  Short limits are waited out up to three times per request, then raised. A `DAILY` limit is
  retried after an hour.
- An answer larger than 20 MB is refused. The host is always `api.hubapi.com`, redirects are
  not followed, and no link from an answer is used.

## Other API pages used

[Associations batch read](https://developers.hubspot.com/docs/api-reference/latest/crm/associations/associate-records/batch/get-associations),
[properties](https://developers.hubspot.com/docs/api-reference/latest/crm/properties/get-properties),
[owners](https://developers.hubspot.com/docs/api-reference/latest/crm/owners/get-owners),
[users](https://developers.hubspot.com/docs/api-reference/latest/crm/objects/users/guide),
[token](https://developers.hubspot.com/docs/api-reference/latest/authentication/oauth-tokens/refresh-oauth-token),
[scopes](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/scopes).

## What the tests cannot prove

The tests use a handwritten HubSpot. Check these against a real account before relying on it:

- search accepts `hs_object_id` `GT` as a filter and `hs_object_id` as the sort;
- user records have `hs_deactivated` and `hs_internal_user_id`, and the latter equals the
  provisioning user id (if not, nobody can read);
- which scopes notes, ticket properties, and the user list really need;
- the archived list returns `archivedAt`, and links for archived notes;
- the error shape of a partial batch read or association read;
- that the token answer lists only scopes the app asked for (others fail the refresh);
- super admin emails are sign-in addresses. A pending invitation cannot be told apart.
