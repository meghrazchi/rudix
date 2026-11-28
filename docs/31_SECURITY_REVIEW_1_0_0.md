# Security Review 1.0.0

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Draft (`1.0.0`, R10-04). Skeleton: no area has been reviewed yet. B2 and C1 fill
  their sections and append their findings; the external penetration test is an operator step.
- `Last Updated`: 2026-11-28
- `Related Docs`: [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [SECURITY.md](./SECURITY.md),
  [29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md),
  [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md)

## Purpose

The internal security review that release `1.0.0` (general availability) requires. It records
what was reviewed, how, and every finding with its severity, status, owner, and target
version. Critical and high findings are fixed before the release, each with a regression test;
medium and low findings are listed with an owner and a target version.

**Disclosure rule.** An open finding is described by its area, severity, owner, and target
version only. It never includes exploitable detail: no reproduction steps, payloads, affected
parameters, or proof of concept. Details stay in the private channel described in
[SECURITY.md](./SECURITY.md) until the fix has shipped. A fixed finding may name the class of
issue and its regression test.

## Scope and method

Not yet reviewed.

## Severity scale

| Severity | Definition |
|---|---|
| critical | Exploitable without authentication or across organisations: data from another tenant, account takeover, remote code execution, or exposure of secrets. Blocks the release. |
| high | Exploitable by an authenticated user to exceed their role or scope, bypass MFA or a policy, or reach private documents they cannot see; or a reliable denial of service of a shared component. Blocks the release. |
| medium | Needs an unusual precondition (a misconfiguration, a privileged insider, a chained issue) or has a limited impact; defence in depth is missing. Fixed or scheduled with an owner and a target version. |
| low | Hardening gap with no known way to exploit it; minor information disclosure. Listed with an owner and a target version. |
| info | Observation or recommendation; no security impact on its own. |

## Findings

| ID | Area | Severity | Status | Owner | Target version | Regression test |
|---|---|---|---|---|---|---|
<!-- v100-B2 findings -->
<!-- v100-C1 findings -->

## Authentication, MFA, SSO and SCIM (B2)

Not yet reviewed.

## Payments webhooks (B2)

Not yet reviewed.

## Secrets handling (B2)

Not yet reviewed.

## Tenant isolation and strict RLS (C1)

Not yet reviewed.

## Upload handling (C1)

Not yet reviewed.

## Prompt-injection defences (C1)

Not yet reviewed.

## MCP and agent tool policies (C1)

Not yet reviewed.

## Webhook and connector egress (C1)

Not yet reviewed.

## External penetration test (operator)

Not yet reviewed. An external penetration test is an operator step outside the repository;
its report is not committed here, and only the findings summary (in the format above) is.

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
