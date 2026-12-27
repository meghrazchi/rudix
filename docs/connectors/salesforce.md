# Salesforce Connector

Read-only. Package: `backend/app/domains/connectors/providers/salesforce/`, key `salesforce`,
REST API `v64.0`.

> **Not ready for new Salesforce apps.** Salesforce requires PKCE for new apps that use the web
> server flow, and the shared sign-in of Rudix does not send it yet. Only an app that is allowed
> to work without PKCE can be connected. See "Open points".

## What is synced

| Setting value | Salesforce object | Item |
|---|---|---|
| `knowledge` (default) | every `...__kav` object, `PublishStatus = 'Online'` | one per article and language |
| `case` | `Case` | one per case |
| `account` | `Account` | one per account |
| `opportunity` | `Opportunity` | one per opportunity |

Each item is a `record` with one `Field label: value` line per filled field, so answers can name
the field. Articles include all custom text area fields, because the customer names the body.
Not synced: case comments, emails, files, feed posts, names of owners and related records, and
encrypted fields. Calculated fields are left out, because a formula can show values of a record
the reader may not open.

## Settings

| Field | Meaning |
|---|---|
| `my_domain` | The part before `.my.salesforce.com`: `acme`, or `acme--uat.sandbox` for a sandbox |
| `objects` | Any of the values above |
| `extra_fields` | API names such as `Case.Root_Cause__c` or `Knowledge.Answer__c` |
| `history_months` | Cases and opportunities changed in this period; default 12, `0` means all. A shorter period takes effect with the next full resync |
| `api_usage_stop_percent` | Pause at this share of the daily API requests of the whole org; default 60 |

## Setup in Salesforce

1. Create an integration user (internal, active). Give it a permission set with:
   - "Read" and "View All Records" on the chosen objects, and read access to the wanted fields;
   - "API Enabled" and "View Setup and Configuration" (permission tables);
   - for articles: read access to Knowledge and visibility of **all** data categories;
   - "Manage MFA in API", used only to read whether a user confirmed their email address.
     Without it no reader has an address, and nobody is matched by email.
2. In Setup, open **External Client App Manager** and create an app with OAuth enabled, the
   Rudix callback address, and the scopes below. New connected apps are off by default.
3. Connect in Rudix and sign in **as the integration user**.

| Scope | Why |
|---|---|
| `api` | Read data through the REST API. Salesforce has no read-only variant, so the permissions of the integration user are what makes the access read-only. The connector sends only `GET` requests to the API |
| `refresh_token` | Sync without a person present |

The token goes only to the `instance_url` of the sign-in answer. It is checked before every use:
`https`, `<my domain>.my.salesforce.com`, nothing else. Redirects are not followed.

## Who can see an item

Every reader is sent as a group, and the groups are worked out again after every sync. A person
must be an active internal user whose profile or permission sets allow reading the object.
Expired, revoked, and session-based assignments do not count.

| Case | Access |
|---|---|
| Record, organization-wide default is read or more | Everyone who can read the object |
| Record, default is private | Share rows (`CaseShare`, `AccountShare`, `OpportunityShare`): people, public groups, queues, roles, roles with subordinates; plus people with "View All" |
| Private record without share rows, or another sharing model | `unknown` |
| Article without data category, shown in the internal app, open sharing | Everyone who can read articles |
| Article with a data category | `unknown`: who sees a category is not available in the data API |
| Article not shown in the internal app, or with private sharing | `unknown` |

Nothing is ever `public`. "Visible in public knowledge base" does not open an article: the flag
does not say that a public site exists.

Known people who are **missing** (too narrow, never too wide): managers above a reader in the role
hierarchy, access to a case or opportunity that follows from its account, territory and manager
groups, and external users. `UserRecordAccess` would include them, but it answers for one user and
200 records per query, which is far beyond a shared daily allowance, and it ignores restriction
rules. Restriction rules do not exist for the four supported objects.

**Fields:** a field is read only when everyone who can read the object can read the field. One
profile without the field removes it for all. When this changes, the items are read again and get
new groups; until then the old groups have no members.

**Permission-only changes:** Salesforce does not mark a record when its sharing changes. Object
permissions, group members, and roles take effect after every sync. Share rows and data categories
are read again every 24 hours in a delta run.

## Changes and deletions

- Changes: `SystemModstamp` since the start of the last run, minus 15 minutes.
- Deletions: the deleted-records call. Salesforce documents 15 days (not 30). When the last sync is
  older than 14 days, or Salesforce has already purged newer deletions (for example after a hard
  delete or an emptied recycle bin), the run fails with "start a full resync" instead of keeping
  deleted records silently.
- Unpublished articles: the article parents changed since the last run, and all of them every 24
  hours, are compared with the published versions.
- Objects removed from the settings are removed from Rudix in the next run.

## Limits

The allowance is shared with the customer's other tools. `Sforce-Limit-Info` is read on every
answer. At the configured share the run pauses for an hour and continues at the same page.
A page is 1 request (2 for private objects) for up to 200 records, and texts are taken from it.
Reading permissions costs about 10 to 20 requests per run, more with thousands of users.

## What the tests cannot prove

Tests use a handwritten org. A trial with a test org must confirm:

- sign-in, refresh, and token rotation with a real app;
- the values of `InternalSharingModel`, also for Knowledge with and without standard sharing;
- that every assignment has `IsActive = true`, and that the permission set of a group already has
  its muted permissions removed;
- that an uncategorized article is open to all article readers, and that the integration user gets
  the categories of every article;
- that unpublishing changes the article parent's `SystemModstamp` (otherwise it takes up to 24
  hours), and that a deleted article is reported for the parent object;
- request counts in a large org.

## Open points

- PKCE is missing in the shared sign-in.
- The shared token refresh sends `scope`. Users report that Salesforce answers with "scope
  parameter not supported"; if so, every refresh fails.

## Sources

Checked in December 2026. `developer.salesforce.com` refuses automated page reads, so its pages
were checked through search extracts and must be read once by a person before launch.

- [New OAuth rules, Winter '27](https://trailhead.salesforce.com/content/learn/modules/salesforce-architect-certification-maintenance-winter-27/discover-whats-new-with-platform-identity-and-access-management-for-winter-27)
- [App security requirements](https://developer.salesforce.com/docs/platform/isvforce/guide/secure-code-ac-eca.html)
- [Create an external client app](https://developer.salesforce.com/docs/platform/headless-identity-impl-guide/guide/headless-identity-create-connected-app.html)
- [Deleted records](https://developer.salesforce.com/docs/platform/api-rest/guide/resources-getdeleted.html)
- [Limit header](https://developer.salesforce.com/docs/platform/api-rest/guide/headers-api-usage.html) and [API limits](https://developer.salesforce.com/docs/platform/salesforce-app-limits-cheatsheet/guide/salesforce-app-limits-platform-api.html)
- [UserRecordAccess](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-userrecordaccess.html) and [CaseShare](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_caseshare.htm)
- [Sharing models](https://developer.salesforce.com/docs/platform/api-tooling/references/tooling-objects/tooling-entitydefinition.html) and [restriction rules](https://developer.salesforce.com/docs/atlas.en-us.restriction_rules.meta/restriction_rules/restriction_rules_considerations.htm)
- [FieldPermissions](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-fieldpermissions.html) and [PermissionSetAssignment](https://developer.salesforce.com/docs/platform/object-reference/references/standard-objects/object-permissionsetassignment.html)
- [Knowledge articles](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_knowledge__kav.htm) and [data category visibility](https://help.salesforce.com/s/articleView?id=000382931&language=en_US&type=1)
- [Confirmed email mark](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_twofactormethodsinfo.htm)
- [Report about `scope` on refresh](https://www.servicenow.com/community/developer-forum/getting-refresh-token-from-salesforce-causing-invalid-request/m-p/2873598)
