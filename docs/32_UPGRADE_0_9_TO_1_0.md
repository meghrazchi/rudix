# Upgrade Guide: 0.9 to 1.0

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Draft (`1.0.0`). Skeleton: each 1.0.0 work package writes its upgrade actions in
  the section it owns; the cumulative sections are written by A3.
- `Last Updated`: 2026-11-28
- `Related Docs`: [CHANGELOG.md](./CHANGELOG.md),
  [29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md),
  [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md),
  [roadmap/V1_0_0_IMPLEMENTATION_PLAN.md](./roadmap/V1_0_0_IMPLEMENTATION_PLAN.md)

## Who this is for

Operators who run Rudix and are moving to release `1.0.0`, and integrators who use the public
API. No `0.x` release was tagged or deployed, so this guide is cumulative from `0.1.0`: it
lists everything a deployment made from any earlier commit needs to do.

<!-- v100-A3 cumulative -->

## Before you upgrade

<!-- v100-A3 cumulative -->
<!-- v100-D1 -->
<!-- v100-D2 -->

## Configuration changes

<!-- v100-A1 -->
<!-- v100-B1 -->
- New, optional: `SSO_INITIATE_RATE_LIMIT_PER_IP_PER_MINUTE` (20) and
  `SSO_INITIATE_RATE_LIMIT_PER_ORG_PER_MINUTE` (300) limit `GET /auth/sso/{org}/initiate`
  (`429 rate_limit_exceeded`); raise them for a large organisation that signs in behind one
  NAT address. `BILLING_WEBHOOK_EVENT_RETENTION_DAYS` (90, minimum 7) sets the age after which
  the daily `billing.purge_webhook_events` task deletes `billing_webhook_events` rows; the beat
  schedule gains that task (default queue).
- Behaviour change: an SSO session satisfies an organisation's MFA requirement only in the
  organisation whose SSO signed the user in. Members who switch from an SSO organisation into
  another organisation with `mfa_required` past its grace period now have to enrol MFA there.
  SSO session rows written without `sso_organization_id` (by 0.9.0 processes that still serve
  SSO sign-ins and refreshes during a rolling deploy) count the session's own organisation as
  the SSO organisation, so they keep the exemption there and nowhere else.
- New MFA error: when a stored MFA secret cannot be decrypted (for example after changing
  `AUTH_MFA_ENCRYPTION_KEY` or its key id), MFA routes answer `503 mfa_unavailable` instead of
  `500`; restore the old key or reset the affected users.
- Just-in-time SSO users are now created with `provisioned_by = "sso"`. Users created by SSO
  before 1.0.0 keep `manual`: there is no reliable marker to backfill them.
<!-- v100-B2 -->
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Database migrations

<!-- v100-B1 -->
- Two migrations, both additive: `20261130_0001` (down `20261129_0003`) adds
  `auth_refresh_sessions.sso_organization_id` with a `NOT VALID` foreign key to
  `organizations` (`ON DELETE SET NULL`) and an index built concurrently, and copies
  `organization_id` into it for live SSO sessions (not revoked, not expired), so sessions opened
  before the upgrade keep the exemption in their own organisation. `20261130_0002` adds
  `billing_subscriptions.reconcile_attempted_at` and builds
  `idx_billing_webhook_events_received` concurrently. Both run before new code takes traffic;
  the concurrent index builds need no maintenance window.
- Downgrade (`alembic downgrade 20261129_0003`) drops the new columns and indexes. The
  recorded SSO organisations and reconcile attempts are lost, and the code must go back to
  0.9.0 with it: SSO sessions are then exempt in every organisation again, and the reconcile
  queue orders by `last_synced_at` only.
<!-- v100-D1 -->
<!-- v100-A3 cumulative -->

## Removed behaviour

<!-- v100-A1 -->
<!-- v100-A2 -->
<!-- v100-A3 cumulative -->

## After the upgrade

<!-- v100-A2 -->
<!-- v100-C1 -->
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
- 2026-11-28: B1 configuration changes and the two migrations.
