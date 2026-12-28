# ServiceNow Connector

Read-only sync of published knowledge articles and tickets (key `servicenow`). It only sends
`GET` requests to the Table API of one instance.

## What is synced

| ServiceNow | In Rudix | Notes |
|---|---|---|
| `kb_knowledge` | `wiki_page` | Published and not past "valid to"; HTML and wiki text |
| `incident`, optional `problem`, `change_request` | `issue` | Description, state, priority, category, configuration item, resolution, and customer-visible comments |

Not synced: work notes, attachments, the names of callers and assignees as fields, and the
separate fields of article templates. Comments keep the author line ServiceNow puts above them.

## Setup

1. Create a dedicated account. Set its **time zone to GMT** and keep its language and date format
   fixed. Give it read access to the synced tables and to `kb_knowledge_base`,
   `kb_uc_can_read_mtom`, `kb_uc_cannot_read_mtom`, `user_criteria`, `sys_user`,
   `sys_user_grmember`, and `sys_user_has_role`, with all fields listed under Access.
   `sys_audit_delete` is optional.
2. The account must be able to filter and sort these tables by `sys_updated_on` and `sys_id`
   (`query_range` access, see [Query ACLs][acl]).
3. Create the OAuth application under **System OAuth > Application Registry**, as described in
   [Create an endpoint for clients to access the instance][app]. Use the Rudix redirect address.
4. Put its client ID and secret in `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `servicenow`, then
   connect in Rudix, signed in to ServiceNow as the dedicated account.

### Scopes

The connector asks for no scope: ServiceNow sets scopes on the application. To make the token
read-only, link a [REST API Auth Scope][scope] for the `GET` method of the Table API to the
application, and avoid `useraccount`, which opens every API the account can use. An account without
write roles is the stronger limit. Rudix accepts a token whose answer names no scope or
`useraccount`. Name a scope of your own in the entry of the client, or the sign-in is refused:

```text
{"provider_key":"servicenow","client_id":"...","client_secret":"...","token_scopes":["<scope>"]}
```

Sign-in uses `oauth_auth.do` and `oauth_token.do`
([authorization code flow][flow]). By default access tokens live 30 minutes and refresh tokens 100
days, so the connection must be signed in again when the refresh token ends.

### Settings

Only the address (`instance`) is asked. The rest is under Advanced and has a default.

| Setting | Default | Meaning |
|---|---|---|
| `instance` | required | The label before `.service-now.com` |
| `tables` | articles, incidents | From a fixed list |
| `knowledge_base_ids` | all | `sys_id` of each base |
| `history_months` | 24 | Tickets not updated for longer are left out (30-day months) |
| `ticket_reader_roles` | none | Roles whose members may read **every** synced ticket |
| `trust_user_emails` | off | Match people by the email in `sys_user` |

Government hosts and custom domains are not supported.

## Access

Nothing is ever marked public. When in doubt an item is `unknown`, which is closed.

**Articles.** A person must match a "can read" criterion of the knowledge base and no "cannot read"
criterion, and the same again for an article with its own criteria or roles
([ServiceNow's rules][kb]). Items name a group (`kb:<id>` or `article:<id>`); its people are worked
out again in every run. Contributors, owners, managers, and administrators can read more in
ServiceNow; they are left out unless a criterion names them.

`unknown`: criteria with a script or without any condition, when no other "can read" criterion can
be evaluated; any "cannot read" criterion with a script, company, department, or location; a base
without "can read" criteria (the result depends on system settings, and hidden rules look the same);
rules or fields the account cannot see; version 2 bases; records outside the global domain.

**Tickets.** An incident is open to its caller and the person who opened it, when their accounts
were active at the last read of the ticket. Watch lists are left out. Problems and changes have no
such readers. Access rules of an instance are scripts and can be stricter than the standard, so a
role such as `itil` opens tickets only after an admin selects it, and that is the admin's statement
that all its members can open every synced ticket. `itil` covers all ticket tables;
`sn_incident_read`, `sn_problem_read`, and `sn_change_read` cover their own. A ticket without any
known reader is `unknown`.

**Emails.** ServiceNow does not verify emails, and people may be able to change their own. They are
sent only with `trust_user_emails`. Without it people link their own account (Profile, Linked accounts). Rudix then asks
the instance for the `sys_user` record of the person who signed in. That person needs read access to
their own record through the Table API, otherwise the link is refused. Accounts for web services only
cannot be linked.

A changed group, role, or criterion takes effect through the group members in the next run. When a
base becomes readable or unknown, or is switched off, the next delta asks for a full pass.

## Sync behavior

- Paging goes by (`sys_updated_on`, `sys_id`) from the last row, never by offset. ServiceNow applies
  the limit before access rules ([Table API][table]), so a short or empty page is not the end; the
  count in `X-Total-Count` decides. More than 10,000 hidden records in a row stop the pass.
- ServiceNow ignores query parts it does not accept and then returns more rows. Every row is checked
  against the query, and a mismatch stops the pass.
- Times in a query can be read in the account's time zone. The last row of each page is looked up by
  its time; a difference stops the pass and asks for GMT.
- A delta covers changes since the last pass started, plus 10 minutes. Retired articles and articles
  moved out of the chosen bases are removed.
- Deletions come from `sys_audit_delete` when readable. Deletions it does not show, articles whose
  "valid to" day passes, and tickets that become too old are found by the regular full pass (every
  `CONNECTOR_SYNC_FULL_PASS_DAYS` days). Changed settings make the next run a full pass.
- [Rate limits][rate] are rules set by each instance; `Retry-After` is followed.
- An answer is limited to 32 MB. A single larger record appears without its content.

## What the tests cannot prove

The tests use an in-memory ServiceNow. Check on a real instance:

- that `X-Total-Count` counts rows hidden by access rules (it cannot count rows that a "before query"
  business rule removes, so no such rule may hide criteria or links from the account);
- that fields the account may not read are missing from the answer, not empty, above all
  `cannot_read_user_criteria` and `sys_domain`;
- how the account's time zone changes query times, and the text ServiceNow gives for `comments`;
- the names and fields of the two `kb_uc_*` tables in the release in use;
- that the standard rule for callers and openers of incidents was not made stricter.

[acl]: https://www.servicenow.com/docs/r/zurich/platform-security/access-control/query-acl-rule.html
[app]: https://www.servicenow.com/docs/r/platform-security/authentication/t_CreateEndpointforExternalClients.html
[flow]: https://www.servicenow.com/docs/r/zurich/platform-security/authentication/authorization-workflow.html
[kb]: https://www.servicenow.com/docs/r/servicenow-platform/knowledge-management/user-access-knowledge.html
[rate]: https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/inbound-REST-API-rate-limiting.html
[scope]: https://www.servicenow.com/docs/r/platform-security/authentication/rest-api-auth-scope.html
[table]: https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html
