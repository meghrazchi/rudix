# Microsoft Dynamics 365

Read-only connector for Dynamics 365 records on the Dataverse Web API (v9.2). Provider key
`dynamics_365`, package `backend/app/domains/connectors/providers/dynamics_365/`.

## What is synced

- **Published knowledge articles** (on by default): title, number, language, keywords, summary, and
  content. Each language and each published version is an item of its own. Drafts, archived, and
  expired articles are left out.
- **Cases, accounts, opportunities** only when an administrator chooses them. They can hold personal
  data, so decide this with your privacy officer.
  - Case: number, title, status, priority, type, description.
  - Account: name, number, industry, website, city, country, description.
  - Opportunity: name, status, estimated value and close date, probability, current situation,
    customer need, proposed solution, description.
- **Notes** on these three (subject and text, without the author). Attached files are not read.

Columns with column security are never asked for. Custom columns, contacts, emails, and other
activities are not read. Text that people typed can still name persons.

## Sign-in

Rudix signs in as an application user (server-to-server, OAuth client credentials). An app
registration belongs to your tenant, and one connection reads one environment.

1. In the [Microsoft Entra admin center](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade),
   register an app for this directory only and create a client secret. It needs **no** API
   permissions and no redirect address.
2. In the Power Platform admin center, open the environment, **Settings, Users + permissions,
   Application users**, and add the app with a custom security role that has only **Read** at
   **Organization** level on: Knowledge Article, Case, Account, Opportunity, and Note (those you
   sync), and User, Team, Business Unit, and Security Role with its privileges.
3. In Rudix, enter the environment address (`acme.crm4.dynamics.com`), the directory (tenant) ID, the
   application (client) ID, and the value of the secret.

The scope is `https://<environment>/.default`; what the app may read is decided by the security role
alone. Do not use System Administrator. A role with less than organization level hides records and
people without an error, so they are missing in Rudix too.

The secret goes only to `login.microsoftonline.com`, the token only to the environment. Both are
sent to no other address: paging and change links to another host, port, or table are refused, and
redirects are not followed. The only `POST` is the one for the token. A secret ends after at most two
years; then connect again. Deleting the secret or the application user ends access.

Allowed are the hosts Microsoft lists for the commercial cloud and GCC (`crm`, `crm2` to `crm9`,
`crm11`, `crm12`, `crm14` to `crm17`, `crm19` to `crm22`, each `.dynamics.com`). GCC High, DoD, and
China have another sign-in and are refused.

## Settings

| Setting | Default |
|---|---|
| What to sync (`record_types`) | knowledge articles |
| Include notes on cases, accounts, and opportunities (`include_notes`) | on |
| Months of cases and opportunities, by last change, 0 for all (`history_months`) | 12 |
| Trust the primary email of every user (`trust_user_emails`) | off |

## Access

Nothing is ever open to everybody. Each record names groups, whose people are worked out from the
security roles after every sync:

| Rudix group | People |
|---|---|
| Organization | a role with organization-level read on the table, own or of a team |
| Business unit of the record | a role of that unit with business-unit read, or of a unit above it with parent-child read |
| Owner | the owning user, with any read on the table |
| Owning team | its members, when a role of the team has read |

- A record **with notes** is shown only to those of them who may also read **all** notes (organization
  level), because a note has its own owner and privilege. When your roles give less, turn notes off.
- Counted are only people who are enabled, licensed, in an enabled business unit, and in the access mode
  Read-Write or Read. Application users never count. A disabled unit disables all units below it,
  and a team of such a unit gives nobody access.
- A role whose own privilege row has a record filter or an unknown depth gives nothing, also when its
  root role is without one. Of several rows the smallest depth counts.
- Not used, which can only close something: record sharing, access teams, manager and position
  hierarchies, and roles with a record filter (preview). `RetrieveSharedPrincipalsAndAccess` would need
  a call for each record, and a share that ends does not mark the record as changed.
- A record without an owner or business unit is `unknown` (closed).
- **Email**: the primary email of a user can be typed in freely, so it counts only when it is also the
  Microsoft user name. Guests have none. With **Trust the primary email of every user** it always
  counts, except for guests. People without a matching email see nothing, and linking an account by
  hand is not possible yet.
- When the secured columns, the environment, or the notes setting change, the old groups become empty
  until the next sync has written the new ones.

## How changes arrive

- Tables with change tracking: Dataverse's change link gives new, changed, reassigned, unpublished, and
  deleted records. Without change tracking, changes come by modification time and deletions with the
  next full pass.
- New and changed notes bring their record. A **deleted** note goes with the next full pass.
- Role, team, and user changes arrive after every sync.
- A sync that ends 24 hours after the last full pass asks for a new one. It is also needed when the
  settings changed, or when the change link is older than six days (Dataverse keeps it for seven) or
  is refused.
- Changes that would remove at least 20 and at least half of the known records remove none and ask for a
  full pass, where the general guard applies.

## Limits

- Dataverse allows an application user 6,000 requests, 20 minutes of execution, and 52 calls at a time
  in 5 minutes per web server. On 429 the run waits as long as Dataverse says. Requests also count
  toward the daily Power Platform allowance.
- A page has at most 50 records and costs two calls, three with notes. A full pass also walks the ids
  of each tracked table (5,000 for a call) for the change link.
- An answer may have 20 MB. A larger one is asked for in halves. A single record that is still larger
  comes without its long texts, and a record with more than 2,000 notes with some of them; the text
  says so.
- Users with their roles: at most 25,000 enabled users. Teams with their members: at most 5,000 teams,
  asked for again in smaller pages when an answer is too large. Dataverse returns at most
  5,000 members of a team this way; the others get no access through it.

## What the tests cannot prove

The tests use a simulated service written from the documentation, never a real environment. Not
verified:

- that `privilegedepthmask` holds 1, 2, 4, and 8 for own records, business unit, business unit and
  below, and organization. Microsoft documents these numbers only for the older SDK. Another number
  gives nobody access;
- that `roleprivileges` has a row for a role or for its root role (`parentrootroleid`), and that both
  are the same;
- that "Team privileges only" (`isinherited`) does not limit a role assigned to a user directly, as
  its description says;
- that `islicensed` is set for everybody who works in the environment; someone without it is left out;
- which error a change link gives after it has ended (400, 404, and 410 are taken as ended);
- that `$select=Privileges` and `Attributes` of a table description can be read by an app without
  customizer rights;
- that every published version of an article has `isrootarticle` false;
- that `odata.maxpagesize` is followed for change links;
- that a change of a record's business unit without another change comes through the change link
  (otherwise with the next full pass, so after about a day).

## Terms

The [Microsoft APIs Terms of Use](https://learn.microsoft.com/en-us/legal/microsoft-apis/terms-of-use)
(October 2025) allow copies only as needed for the intended use, and ask to keep them up to date and to
delete them when the customer leaves. They name Graph, Entra, and Office 365, not Dataverse; no clause
about indexing or AI use was found. Check the agreement that covers your Dynamics 365.

## Sources (checked 2026-12-27)

All below `https://learn.microsoft.com/en-us/`:

- Sign-in: `power-apps/developer/data-platform/build-web-applications-server-server-s2s-authentication`
- Regions: `power-platform/admin/new-datacenter-regions`
- Requests and errors: `power-apps/developer/data-platform/webapi/compose-http-requests-handle-errors`
- Queries: `power-apps/developer/data-platform/webapi/query/overview`, `.../query/page-results`,
  `.../query/join-tables`, `.../query-metadata-web-api`
- Change tracking: `power-apps/developer/data-platform/use-change-tracking-synchronize-data-external-systems`
- Limits: `power-apps/developer/data-platform/api-limits`
- Security: `power-platform/admin/security-roles-privileges`, `power-platform/admin/wp-security-cds`,
  `power-apps/developer/data-platform/security-access-coding`, `power-platform/admin/delete-business-unit`
- Tables: `power-apps/developer/data-platform/reference/entities/knowledgearticle` (and `incident`,
  `account`, `opportunity`, `annotation`, `roleprivileges`), and
  `power-apps/developer/data-platform/webapi/reference/role` (and `team`, `systemuser`, `entitymetadata`,
  `attributemetadata`, `securityprivilegemetadata`)
