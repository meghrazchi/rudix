# Support and incident process

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Active (1.0.0, R10-05); the rota, channels, and response targets are operator
  inputs and are not filled in; no incident has been run through this process yet
- `Last Updated`: 2026-11-28
- `Related Docs`: [README.md](./README.md), [../SECURITY.md](../SECURITY.md),
  [../12_EVALUATION_AND_MONITORING.md](../12_EVALUATION_AND_MONITORING.md),
  [../11_SECURITY_AND_PRODUCTION_CHECKLIST.md](../11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [../roadmap/V1_0_0_RELEASE_READINESS.md](../roadmap/V1_0_0_RELEASE_READINESS.md)

Scope: how a customer or monitoring report becomes an owned incident, who does what, how the
public status page is kept honest, and how an incident is closed with a postmortem. Technical
recovery steps live in the scenario runbooks listed in [README.md](./README.md); this document
says who runs them and what is communicated.

Rules that apply to every step: name roles, never people; never paste secrets, URLs with
credentials, document text, or customer data into a ticket, chat, or postmortem; write no
figure (duration, impact, RPO, RTO) that was not measured.

## Severity levels

| Level | Meaning | Examples | First response | Updates | Resolution target |
|---|---|---|---|---|---|
| SEV1 | Service down or data at risk for many customers | API or sign-in down, cross-tenant data exposure, backups failing and a restore needed | to be set by the operator | to be set by the operator | to be set by the operator |
| SEV2 | A major function is broken or badly degraded, with no workaround | Uploads or chat failing for one organization, ingestion stalled, WebSocket chat unavailable | to be set by the operator | to be set by the operator | to be set by the operator |
| SEV3 | A partial or minor problem with a workaround | One connector failing, slow admin report, wrong text in the UI | to be set by the operator | to be set by the operator | to be set by the operator |
| SEV4 | Question, request, or cosmetic issue | How-to questions, feature requests | to be set by the operator | none | to be set by the operator |

Pick the higher level when unsure and lower it later. Any suspected security or data exposure
issue is handled as a security incident (below) whatever its apparent size.

## Intake channels

All values are placeholders; the operator fills in the real ones, and none is written here.

| Channel | Used for | Address | Watched by |
|---|---|---|---|
| Support inbox | Customer questions and reports | `<support-email: operator fill in>` | Support on duty |
| In-product contact form | Public requests (`POST /contact`, docs/07) | the configured `CONTACT_RECEIVER_EMAIL` | Support on duty |
| Alerting | Prometheus and Sentry alerts (docs/12) | `<paging-service: operator fill in>` | On-call engineer |
| Security reports | Vulnerability reports | `<security-contact: operator fill in>`, see [../SECURITY.md](../SECURITY.md) | Security lead |
| Incident channel | One per incident, created by the incident commander | `<chat-channel: operator fill in>` | Everyone involved |

## Triage

1. **Acknowledge** the report in the channel it arrived on and open a ticket. Record the time
   received, the reporter's role (not their personal data), the organization identifier when
   known, the request ID or trace ID the product shows, and the visible symptom.
2. **Reproduce or confirm** with monitoring first: `GET /api/v1/ready`, the dashboards and
   alerts in docs/12, and the public status page.
3. **Classify** the severity using the table above and name the affected components (API,
   document processing, retrieval and chat, integrations, web app).
4. **Decide**: SEV1 and SEV2 start an incident (next section). SEV3 and SEV4 stay tickets with
   an owner and a next update time.
5. **Find the runbook**: [BACKUP_AND_RESTORE.md](./BACKUP_AND_RESTORE.md) and the `DR_*.md`
   scenarios for data stores and credentials, docs/27 for workers, the outbox, and the
   dead-letter queue, docs/17 for connectors, docs/28 for Kubernetes.

## Roles

| Role | Responsibility | Not responsible for |
|---|---|---|
| Incident commander | Owns the incident from declaration to close; sets severity; decides on rollback, failover, restore, and customer communication; assigns the other roles | Typing the fix |
| Communications | Writes status page updates and customer messages; keeps the update cadence; is the only voice outside the incident channel | Debugging |
| Scribe | Keeps the timeline (UTC times, actions, decisions, who decided) in the incident channel or ticket; collects links to evidence | Deciding |
| On-call engineer | First responder; runs the runbook steps and reports findings to the commander | Customer messages |
| Security lead | Takes over any incident that involves exposure of credentials or data | |
| Data protection lead | Decides on notification duties when personal data is affected | |

One person may hold several roles in a small incident, but the commander and the person
changing production should not be the same person in a SEV1. The commander can hand the role
over by saying so in the channel; the scribe records the time.

## Running an incident

1. The on-call engineer declares the incident in the incident channel, naming the severity and
   the affected components, and the first person to take command says so.
2. The commander assigns communications and scribe, and sets the next update time.
3. Communications publishes the first status page update (next section) as soon as impact is
   confirmed, not when the cause is known.
4. The on-call engineer follows the matching runbook. Changes to production are announced in
   the channel before they are made and recorded by the scribe.
5. Mitigate before diagnosing fully: rollback of a release (docs/14), a feature flag off, a
   scaled-up pool, or a failover, whichever the runbook offers.
6. Resolve: verify with the runbook's Verification section, publish the resolved update, and
   keep the incident in monitoring status until the signals have been normal for the period the
   commander chose.
7. Close: the commander records the end time, assigns the postmortem owner, and sets the
   postmortem date.

## Status page updates

The public status page (`/status`) is fed by the admin incidents of the organization named by
`PUBLIC_STATUS_ORGANIZATION_SLUG` (F158; docs/07 "GET `/status`"). Use the admin UI at
`/admin/status` or the API:

| Step | How |
|---|---|
| Open | `POST /api/v1/admin/incidents` with `title`, `severity` (`low`, `medium`, `high`, `critical`), `affected_services`, `message`, and `is_public: true` |
| Update | `PATCH /api/v1/admin/incidents/{id}` to change the status (`investigating`, `identified`, `monitoring`, `resolved`); `POST /api/v1/admin/incidents/{id}/notes` to add a note |
| Resolve | Set the status to `resolved`; the incident moves to the 30-day history |
| Maintenance | An incident whose title, message, or services mention "maintenance" is shown as scheduled maintenance |

How an incident maps to components: `affected_services` and the title are matched against
keywords per component (web app, API, document processing, retrieval and chat, integrations);
`critical` and `high` show an outage, `medium` and `low` a degradation. With
`STATUS_PAGE_PROBES_ENABLED` the page also degrades components from dependency probes (docs/12,
"Status page probes (1.0.0)"); an incident is still needed to explain a customer-visible
problem. Rules for the text: say what customers see and what is being done, in plain words;
no hostnames, vendor error text, customer names, or causes that are not confirmed; no
estimate of a fix time unless the commander approved it.

## Escalation

| When | Escalate to | How |
|---|---|---|
| No acknowledgement within the first-response target | Next person on the rota, then the incident commander | `<paging-service: operator fill in>` escalation policy |
| Severity raised to SEV1 | Incident commander and platform owner | Incident channel plus a page |
| Credentials, tokens, or data may be exposed | Security lead; see "Security incidents" | Page and [DR_CREDENTIAL_COMPROMISE.md](./DR_CREDENTIAL_COMPROMISE.md) |
| Personal data affected | Data protection lead | Through the security lead |
| Cloud or provider outage | Platform owner (provider support case) | Provider console |
| Fix needs a restore | Incident commander approves; platform owner runs | [BACKUP_AND_RESTORE.md](./BACKUP_AND_RESTORE.md) |

## Security incidents

Anything that may expose credentials, tokens, customer data, or a cross-tenant boundary is a
security incident from the first report.

1. Do not open a public issue or write exploitable detail in a ticket, chat, or status
   update. Follow [../SECURITY.md](../SECURITY.md) for reporting, acknowledgement, and
   disclosure.
2. The incident commander brings in the security lead immediately; the security lead owns
   containment, evidence preservation, and the decision to rotate secrets
   ([DR_CREDENTIAL_COMPROMISE.md](./DR_CREDENTIAL_COMPROMISE.md)).
3. The data protection lead decides on notifications; communications sends none before that
   decision.
4. The status page says only that a service is affected and what customers should do, never
   the vulnerability.
5. The postmortem for a security incident is shared with the people named by the security
   lead and is not published.

## Postmortem

Hold it within the period the commander set, blameless, for every SEV1 and SEV2 and for any
incident that surprised the team. Name roles, not people. Template:

```text
# Postmortem: <short title>

- Incident: <ticket or incident id>, severity <SEV>, components <list>
- Commander / communications / scribe: <roles filled by>
- Detected: <UTC time> by <alert | customer report | engineer>
- Mitigated: <UTC time>   Resolved: <UTC time>   (from the scribe's timeline, not estimated)

## Impact
What customers saw, how many organizations (counted from logs or metrics, with the source),
and whether any data was lost or exposed.

## Timeline (UTC)
<time> <event or decision> (<who by role>)

## Root cause and contributing factors
<what happened and why the safeguards did not stop it>

## What went well / what went badly / where we were lucky

## Follow-ups
| Action | Owner (role) | Due | Ticket |
|---|---|---|---|

## Changes to runbooks, alerts, or this process
<links to the pull requests>
```

Measured recovery times from a real restore also go into
[RESTORE_DRILL_LOG.md](./RESTORE_DRILL_LOG.md).

## On-call rota

Operator: fill in. This table holds roles and dates only; contact details stay in the paging
service.

| Week starting (UTC) | Primary on-call (role holder) | Secondary | Incident commander on call | Handover done |
|---|---|---|---|---|
| operator: fill in | operator: fill in | operator: fill in | operator: fill in | |

Review the rota, the channels, and the response targets above before the `1.0.0` tag, then at
least every quarter and after every SEV1. Exercise this process once (a tabletop on staging is
enough) and record the date in the readiness checklist
([../roadmap/V1_0_0_RELEASE_READINESS.md](../roadmap/V1_0_0_RELEASE_READINESS.md), R10-05).
