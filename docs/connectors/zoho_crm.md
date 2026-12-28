# Zoho CRM

Read-only connector (key `zoho_crm`) for one Zoho CRM organization per connection, API v8.

## What is synced

| Item | Content |
|---|---|
| Deals | Name, amount, stage, probability, closing date, kind, lead source, next step, account, contact, owner, description, notes |
| Accounts | Name, industry, kind, rating, website, revenue, employees, city, country, parent account, owner, description, notes |
| Leads (not converted ones) | Name, company, job title, status, source, industry, rating, website, revenue, employees, city, country, owner, description, notes |
| Solutions (Zoho CRM's knowledge articles) | Title, status, owner, question, answer, notes |

Not synced: mail, contacts as items, email addresses and telephone numbers of leads and accounts,
attachments, custom fields and modules, activities, drafts, the recycle bin, and comments on
solutions. At most 1,000 notes of a record are read. Zoho shortens fields in its rich text format
to 500 characters in lists; the standard long fields are plain text and come whole.

A field is left out when it is hidden from a profile that may view the module, because one text is
kept for all readers. The name of a linked account or contact is written only when that module is
public in the organization and visible to every profile that sees the record. Notes are left out of
a module when a profile that may view the module may not view notes.

## Setup

1. Open the [Zoho API Console](https://api-console.zoho.com/) and add a **Server-based
   Application** with the callback address of your Rudix installation. An app works in its own data
   center first; switch on the other data centers in its settings when customers use them, with
   the same credentials for all of them, because Rudix holds one id and secret.
2. Give Rudix the client id and secret.
3. In Rudix, choose the Zoho address and sign in **as a Zoho CRM administrator**. Another person is
   refused: only administrators can read all notes and the rights of all people.

| Setting | Default | Meaning |
|---|---|---|
| `zoho_domain` (asked before the sign-in) | none | End of the address Zoho CRM is opened with |
| `objects` | all four | Deals, accounts, leads, solutions |
| `include_notes` | on | Add the notes of each record |

### Data centers

Zoho keeps an account in one data center. Only the ones whose API address Zoho documents are
offered, and the sign-in and the API of a connection are always the pair of one line:

| Setting | Sign-in | API |
|---|---|---|
| `zoho.com` | `accounts.zoho.com` | `www.zohoapis.com` |
| `zoho.eu` | `accounts.zoho.eu` | `www.zohoapis.eu` |
| `zoho.in` | `accounts.zoho.in` | `www.zohoapis.in` |
| `zoho.com.au` | `accounts.zoho.com.au` | `www.zohoapis.com.au` |
| `zoho.jp` | `accounts.zoho.jp` | `www.zohoapis.jp` |
| `zohocloud.ca` | `accounts.zohocloud.ca` | `www.zohoapis.ca` |
| `zoho.sa` | `accounts.zoho.sa` | `www.zohoapis.sa` |
| `zoho.ae` | `accounts.zoho.ae` | `www.zohoapis.ae` |
| `zoho.com.cn` | `accounts.zoho.com.cn` | `www.zohoapis.com.cn` |

The `api_domain` of the token answer must be exactly the API address of the chosen line, otherwise
nothing is sent. Sandbox and developer organizations have other addresses and are refused. The
United Kingdom and Singapore have a sign-in address, but no documented API address was found, so
they are not offered yet.

### Scopes

`ZohoCRM.modules.deals.READ`, `ZohoCRM.modules.accounts.READ`, `ZohoCRM.modules.leads.READ`,
`ZohoCRM.modules.solutions.READ`, `ZohoCRM.modules.notes.READ` for the content;
`ZohoCRM.users.READ`, `ZohoCRM.org.READ`, `ZohoCRM.settings.data_sharing.READ`,
`ZohoCRM.settings.fields.READ`, `ZohoCRM.settings.profiles.READ`,
`ZohoCRM.settings.roles.READ` to work out who may read it. There is no write scope.

## Access

Nothing is ever `public`. An item names one group, and the people of the group are worked out after
every sync:

- **Module is public in the organization** (read only, read and write, or with delete): every active
  user who accepted the invitation and whose profile may view the module.
- **Module is private**: of these people, the owner, the users in roles above the owner's role (only
  when the organization uses the role hierarchy), and administrators.
- **Unknown (closed)**: the sharing default of the module is missing or not known, or a private
  record has no owner.

A group also names the organization, the module, and the fields that the text holds. So without
reading a record again:

- a person whose profile no longer sees one of these fields, or the notes, loses the text, as does
  everybody when the module of a linked account or contact becomes private, until the full pass that
  follows has written the text without it;
- nobody has a group of a module that Zoho refuses now;
- nobody has a group of another Zoho organization. When the connection changes to another one while
  a sync runs, that sync fails and the next one reads everything.

Left out, because the API does not say reliably who gets a record through them: sharing rules,
records shared by hand, territories, "share data with peers", and managers in a reporting
hierarchy. Zoho's help says that these only add readers, so such people see less in Rudix than in
Zoho, never more.

An email address is given only for active users who accepted the invitation. Zoho's documentation
does not say that a later change of the address is confirmed. An address opens documents only to
the Rudix member it belongs to. Account linking is not offered.

## When changes arrive

| Change | Arrives |
|---|---|
| New or edited record, new owner, new or edited note, deleted record, converted lead | next sync |
| A user, role, or profile that changes who is in a group; a module that becomes private | next sync (rights are remembered for up to 5 minutes) |
| A module that becomes public | the sync after the next one (full pass) |
| A field or the notes hidden from a profile | next sync for the people with that profile; the text without the field comes with the full pass after it |
| A module that Zoho refuses | next sync: its records have no readers, and are kept until Zoho answers again or says they are gone |
| Deleted note, renamed linked account | next full pass (`CONNECTOR_SYNC_FULL_PASS_DAYS`) |

More than 200 removals in one delta run are checked by a full pass, which reads every missing record
by id before it is removed. A missing record that Zoho denies by itself (403, 404, 410) while the
rest of the module can be read is removed; after another answer it stays. A record whose notes are
refused is kept without them, and a note that does not name its record is left out.

## API credits

Zoho counts [credits](https://www.zoho.com/crm/developer/docs/api/v8/api-limits.html) over 24 hours
for all tools of the customer together: 5,000 in the Free edition, 50,000 plus an amount per user
in the paid ones. The connector is built around that:

- A list of up to 100 records costs 1 credit. The notes of one record cost 1 more, so a long pass
  first reads which records have notes (1 credit for 200 notes) and asks only for those.
- Rights and fields cost 10 credits for the sharing defaults plus about 1 per profile and user page,
  and 2 per module.
- A sync without changes costs about 40 credits; hourly that is about 1,000 a day. In the Free
  edition, do not sync more often than hourly.
- 10,000 records of which 2,000 have notes cost roughly 2,200 credits in a full pass.
- When fewer than 500 credits are left, or Zoho says the day is used up, the run waits for an hour at
  a time. Too many calls at once are waited out for seconds.

## Terms

The [developer terms](https://www.zoho.com/developer/terms.html) forbid moving customer data
without the customer's knowledge and explicit consent. No clause about indexing or AI use of
CRM data by a third party was found; have it checked before offering the connector.

## Not verified

No real account was used. To check with one:

- that `If-Modified-Since` works together with `sort_by=Modified_Time` and for `Notes` and
  `deleted` (when the time is ignored, the lists are read by page token and old rows are skipped,
  which costs more credits);
- that a page token works for `Notes`, and that `ids` takes 100 ids;
- how Zoho answers a request by `ids` when some or all are gone (204 and missing rows are taken for
  gone, an error is not);
- the names of the view permissions of modules other than leads (matched by module and the
  documented beginning `Crm_Implied_View_`), and what a profile says about notes;
- that `ActiveConfirmedAdmins` lists the people with the administrator profile only;
- that `iso_code` of the organization is its currency (used when a record names none);
- the code and headers of the 429 answer for a used-up day;
- the web address of a record (`/crm/org<number>/tab/Potentials/<id>`), known from Zoho's community
  pages only;
- that a revoked token may be sent in the body: the documentation shows it in the address, where a
  secret does not belong. If Zoho ignores it, remove the app under "Connected Apps" in the Zoho
  account after disconnecting;
- whether the token answer names the scopes.

## Sources

- API v8: [records](https://www.zoho.com/crm/developer/docs/api/v8/get-records.html),
  [deleted records](https://www.zoho.com/crm/developer/docs/api/v8/get-deleted-records.html),
  [notes](https://www.zoho.com/crm/developer/docs/api/v8/get-notes.html),
  [related records](https://www.zoho.com/crm/developer/docs/api/v8/get-related-records.html),
  [users](https://www.zoho.com/crm/developer/docs/api/v8/get-users.html),
  [organization](https://www.zoho.com/crm/developer/docs/api/v8/get-org-data.html),
  [roles](https://www.zoho.com/crm/developer/docs/api/v8/get-roles.html),
  [profiles](https://www.zoho.com/crm/developer/docs/api/v8/get-profiles.html),
  [fields](https://www.zoho.com/crm/developer/docs/api/v8/field-meta.html),
  [sharing defaults](https://www.zoho.com/crm/developer/docs/api/v8/retrieve-data-sharing-settings.html),
  [status codes](https://www.zoho.com/crm/developer/docs/api/v8/status-codes.html),
  [scopes](https://www.zoho.com/crm/developer/docs/api/v8/scopes.html)
- Sign-in: [authorization](https://www.zoho.com/crm/developer/docs/api/v8/auth-request.html),
  [tokens](https://www.zoho.com/crm/developer/docs/api/v8/access-refresh.html),
  [giving tokens back](https://www.zoho.com/crm/developer/docs/api/v8/revoke-tokens.html),
  [data centers](https://www.zoho.com/accounts/protocol/oauth/multi-dc.html),
  [API addresses](https://www.zoho.com/workdrive/developer/docs/api/v1/getting-started-multi-dc-support.html)
- Rights: [data sharing](https://help.zoho.com/portal/en/kb/crm/security-control/manage-data-sharing/articles/data-sharing-rules),
  [roles and profiles](https://help.zoho.com/portal/en/kb/crm/faqs/roles-and-profiles/articles/faqs-roles-and-profiles),
  [who sees a record](https://help.zoho.com/portal/en/kb/partner-support-solutions-tbs/troubleshooting-steps/zoho-crm-partner-support-tbs/articles/explore-how-records-are-shared-acorss-users-in-zoho-crm-a-troubleshooting-guide),
  [territories](https://help.zoho.com/portal/en/kb/crm/security-control/territory-management/articles/territory-decision-management)
