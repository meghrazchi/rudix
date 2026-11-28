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
- The performance sign-off (`R10-03`) is an operator step on the production topology:
  [roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md](./roadmap/V1_0_0_PERFORMANCE_SIGNOFF.md) lists the
  runs (`RUDIX_LOAD_PROFILE=target` and `soak`, `ci/load/failure_injection.py`) and holds no
  result until they happen. The harness changes nothing in a deployment.
<!-- v100-D2 -->
- Release readiness: [roadmap/V1_0_0_RELEASE_READINESS.md](./roadmap/V1_0_0_RELEASE_READINESS.md) lists every
  exit criterion with its evidence or `operator: not yet done`; the support and incident process
  is [runbooks/SUPPORT_AND_INCIDENT_PROCESS.md](./runbooks/SUPPORT_AND_INCIDENT_PROCESS.md).

## Configuration changes

<!-- v100-A1 -->
- Delete `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` from every env file and secret
  store. Both were removed in `1.0.0`; a value still set is ignored and logs the startup warning
  `settings.removed_setting_present` (name only).
<!-- v100-B1 -->
<!-- v100-B2 -->
<!-- v100-D2 -->
- Staging and production refuse to start with `AUTH_MFA_ENABLED` true (the default) and neither
  `AUTH_MFA_ENCRYPTION_KEY` nor `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` set. Add one to the env file
  or Secret before the upgrade; `deploy/scripts/check_deploy_env.sh` now reports it (error for
  production, warning for staging). Optional: `STATUS_PAGE_PROBES_ENABLED=true` (default false)
  lets the public status page degrade components from dependency probes (docs/12, "Status page
  probes (1.0.0)"); the response shape does not change.
<!-- v100-A3 cumulative -->

## Database migrations

<!-- v100-B1 -->
<!-- v100-D1 -->
- Data removal is optional, operator-run, and never part of the upgrade itself: no migration
  and no scheduled task drops anything. After a backup
  ([runbooks/BACKUP_AND_RESTORE.md](./runbooks/BACKUP_AND_RESTORE.md)) you may drop a
  pre-partition `<table>_legacy_<yyyymm>` table with
  `scripts/partition_table.py drop-legacy` (docs/06, "Retention and partitioning") and retired
  Qdrant generations with `scripts/vector_index.py drop-retired` (docs/27, "Reindex and alias
  swap"). Both are dry runs by default, compare the old data with its replacement first, and
  cannot be undone once confirmed. No partition conversion has run in any `0.x`, so most
  deployments have no legacy table.
- `drop-retired` (and the opt-in beat task behind `VECTOR_INDEX_AUTO_DROP_RETIRED`) now
  refuses a retired generation unless the active one is verified, holds at least 98% of its
  points (`--min-ratio`), and was written or activated after the retirement. The CLI exits 1
  when it refuses a generation; scripts that ran it with `--yes` should check the exit code.
<!-- v100-A3 cumulative -->

## Removed behaviour

<!-- v100-A1 -->
- `?token=` on `/chat/ws` is gone. Browsers already use `?ticket=` from `POST /chat/ws-ticket`;
  non-browser WebSocket clients must send an `Authorization: Bearer <credential>` header. A
  `?token=` handshake closes with `4401` (`query_token_removed`); watch
  `rudix_chat_ws_auth_total{method="query_token",outcome="rejected"}` after the upgrade.
- `CHAT_PIPELINE_V2` had no effect since `0.5.0`; nothing to replace.
- Kept with a removal version (docs/29 "Removed and kept in 1.0.0"): the two `501` scaffolds
  (`1.1.0`), the `detail` error alias (only in `/api/v2`), `NEXT_PUBLIC_AUTH_LEGACY_SESSION_READ`,
  the seven `FEATURE_ENABLE_*` flags deprecated in `0.9.0`, `SSO_CALLBACK_TOKEN_IN_URL`, and
  `NEXT_PUBLIC_SENTRY_CLIENT=legacy` (all `1.1.0`).
<!-- v100-A2 -->
<!-- v100-A3 cumulative -->

## After the upgrade

<!-- v100-A2 -->
<!-- v100-C1 -->
<!-- v100-D2 -->
- After the upgrade, if you enabled `STATUS_PAGE_PROBES_ENABLED`, check
  `rudix_status_probe_up{dependency}` and that `GET /api/v1/status` still reports `operational`.
<!-- v100-A3 cumulative -->

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
