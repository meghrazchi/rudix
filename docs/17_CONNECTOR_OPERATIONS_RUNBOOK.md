# 17 - Connector Operations Runbook

## Purpose

This runbook covers the operational workflow for connector providers in staging
and production: setup, contract validation, rollout, health monitoring,
troubleshooting, rollback, reconnect, secret rotation, and provider outages.

## Rollout Controls

Connector execution is gated by two settings:

- `FEATURE_ENABLE_CONNECTORS`
- `CONNECTOR_ROLLOUT_STAGE`

Supported rollout stages:

- `off` - disable connector creation, refresh, disconnect, OAuth completion, and sync operations
- `development` - enable only in development deployments
- `staging` - enable only in staging deployments
- `production` - enable only in production deployments
- `all` - enable in every non-test deployment

If the rollout stage is `off`, the runtime treats the connector platform as
disabled even if the feature flag is still set to true.

## Health and Observability

Use the admin health endpoint to inspect connector status:

- `GET /api/v1/admin/connectors/health`

The response includes:

- organization scope
- generated range
- overall connector platform status
- per-provider connection, sync, retry, skip, ingestion, and citation counts
- average latency and top error codes

Provider-specific signals are derived from:

- sync run lifecycle data
- connector audit events
- document and citation provenance
- structured connector logs

Sync runs (0.6.0, R06-11) also report progress while they run:
`GET /api/v1/connectors/sync-runs/{id}` returns `pages_committed` and `checkpoint_at` (the
last page commit), next to `items_seen`, `items_upserted`, and `items_deleted`. The `progress`
object says in one sentence what the run does, what it waits for, or why it stopped.

Worker metrics (on the worker metrics port):

| Metric | Labels | Meaning |
| --- | --- | --- |
| `rudix_connector_sync_pages_total` | `provider`, `mode` | Pages committed (`full`, `incremental`) |
| `rudix_connector_sync_rate_limited_total` | `provider`, `outcome` | Provider rate limits: `inline` (slept, same page retried) or `requeued` (checkpointed, re-enqueued) |
| `rudix_connector_sync_deferred_total` | `reason` | Runs held back or re-enqueued: `org_cap`, `connection_cap`, `lease_held`, `lease_lost`, `rate_limit`, `error`, `budget`, `time_limit`, `stale` |
| `rudix_connector_sync_stopped_total` | `code` | Runs that failed, by error code |
| `rudix_connector_sync_stalled_runs` | `state` | Unfinished runs without progress for longer than `CONNECTOR_SYNC_STALL_SECONDS`: `running`, `queued`, `waiting` |
| `rudix_worker_tenant_mismatch_total` | `task` | Items an adapter returned for another organization or connection (skipped) |

Structured logs: `connector.sync.page_committed`, `connector.sync.rate_limited`,
`connector.sync.retry_scheduled`, `connector.sync.cancelled`, `connector.sync.resumed`,
`connector.sync.lease_lost`, `connector.sync.cap_deferred`, `connector.sync.requeued`,
and `connector.sync.stale_runs_requeued` (beat). They carry run, organization, and
provider identifiers and counters, never item content.

## New Provider Checklist

Before merging a new provider:

1. Register the provider in the shared provider registry.
2. Implement the adapter and normalizer behind the shared connector contract.
3. Add provider fixtures and contract tests using the shared harness.
4. Verify sync, delta, download, and ingestion behavior against the fake provider.
5. Document provider-specific setup and limitations in the connector platform docs.
6. Add the provider to the connector contract CI job if it is meant to ship with the default bundle.

## Rollout Checklist

Use this sequence for a new provider or a major connector change:

1. Merge adapter and contract test coverage.
2. Deploy to development with the connector platform enabled.
3. Confirm `/api/v1/admin/connectors/health` shows healthy or expected degraded signals.
4. Roll out to staging with the feature flag enabled and the rollout stage pinned to `staging`.
5. Validate reconnect, refresh, and sync failure handling under a staging dataset.
6. Promote to production by moving `CONNECTOR_ROLLOUT_STAGE` to `production`.
7. Leave the feature flag on and roll back by moving the stage back to `off` if needed.

## Troubleshooting

### No provider appears in the UI

- Confirm the provider registration exists in the shared registry.
- Check that the connector platform rollout is enabled for the deployment.
- Verify the backend logs include the provider key and connection identifier.

### Sync runs are failing

A failed sync writes an in-app notice (`connector_sync_issue`) for the organization's active
owners and admins. A person has at most one unread notice per connection; the next failure after
it was read writes a new one. The notice names the connection, not the error.

- Check `/api/v1/admin/connectors/health` for provider-specific error codes.
- Inspect the connector sync run and audit logs for rate limits, skipped items,
  ingestion failures, and OAuth refresh failures.
- Verify the provider credential is still valid and scoped correctly.
- A rate limit no longer fails a run (0.6.0). A run that shows `running` with an
  unchanged `checkpoint_at` and `rudix_connector_sync_rate_limited_total{outcome="requeued"}`
  rising is waiting for the provider's Retry-After; it resumes on its own. Lower
  `CONNECTOR_SYNC_MAX_CONCURRENT_PER_CONNECTION` if one connection keeps hitting limits.
- `error_details.code` on a failed run: `auth_error` (token refresh failed; reconnect),
  `permission_denied`, `connection_not_active`, `adapter_not_found`, `setup_incomplete`,
  `sync_error`, `task_terminal_failure` (the task gave up after its retries), or one of the codes
  in the next section.
- A run stuck in `queued` with `rudix_connector_sync_deferred_total{reason=~".*_cap"}`
  rising is held back by a concurrency cap and retried every
  `CONNECTOR_SYNC_CAP_RETRY_SECONDS`.
- A run stuck in `running` whose heartbeat is older than `CONNECTOR_SYNC_STALE_SECONDS`
  is re-enqueued by `connectors.sync.reap` (beat, every
  `CONNECTOR_SYNC_REAP_INTERVAL_SECONDS`); check that beat and a worker on the
  connector sync queue are up.

### A sync makes no progress

No run stays silent: it goes on, shows what it waits for, or ends with a code.

| What people see | Meaning | Ends |
| --- | --- | --- |
| Waiting until another sync has finished | A concurrency cap | When a place is free |
| The source asked to wait | Rate limit | After `CONNECTOR_SYNC_MAX_DEFERRALS` waits without progress: `rate_limited_too_long` |
| Trying again (attempt x of y) | Temporary error of the source or the database | After `CONNECTOR_SYNC_MAX_RETRIES` tries: `source_unavailable`, `source_timeout`, `database_unavailable`, or `no_progress` |
| Interrupted | The worker stopped; the sweep continues the run | After `CONNECTOR_SYNC_MAX_RESUMES` interruptions at the same place: `worker_lost` |
| Checking whether missing items are really gone | See below | With the second full pass |

- `paging_loop`: the source sent a cursor again, or `CONNECTOR_SYNC_MAX_IDLE_PAGES` pages without a
  new item. `listing_incomplete`: it said there is more but not where. Nothing was removed. Read
  everything again; when it repeats, the connector has a defect.
- `too_many_bad_items`: more than `CONNECTOR_SYNC_MAX_SKIPPED_ITEMS` items (or a tenth) could not be
  used. The audit log names them (`sync_item_skipped` with the error type).
- **Many items are missing.** When a full pass misses at least
  `CONNECTOR_SYNC_DELETE_GUARD_MIN_ITEMS` items and `CONNECTOR_SYNC_DELETE_GUARD_PERCENT` of the
  source, nothing is removed (`deletions_held` on the run). A second full pass starts after
  `CONNECTOR_SYNC_DELETE_CONFIRM_SECONDS` and removes only what is missing from both.
- **People lost access to documents they reach through a group.** The source stopped letting the
  connection read that group (log event `connector.sync.group_members_expired`). After
  `CONNECTOR_GROUP_MEMBERS_MAX_AGE_SECONDS` (7 days) without a successful read, a sync empties the
  group in Rudix, also a sync that fails for another reason. Give the connected account the right to read the group again; the next sync
  restores the members.
- **A right that was taken away on a single SharePoint file still works.** Microsoft does not report
  it as a change. Each sync checks `CONNECTOR_ACCESS_CHECKS_PER_RUN` (200) files, longest unchecked
  first; a full sync checks all at once. Raise the value or sync more often for large libraries. The log
  event `connector.sync.access_checks_failed` says that a part of the checks failed; one file that
  breaks a call goes to the end of the line, the others are checked.
- **Files shared with a SharePoint site group stay closed.** The log event
  `connector.sharepoint.site_groups_unreadable` counts groups that were refused: an administrator has
  to allow `AllSites.Read` (`docs/connectors/microsoft_sharepoint_onedrive.md`).
- **A member does not find a document they can open in the source.** The source may not give their
  verified address. They link their own account under Profile, Linked accounts. The permissions tab of
  the connection says how many members did. A link works at once, for the readers the last sync stored.
- **Linking fails.** The provider refuses the sign-in when a scope for linking is missing on the app
  (`docs/connectors/`), or when the callback address is not the registered one. The address is
  `redirect_uri` of the client in `CONNECTOR_OAUTH_CLIENTS`, otherwise it is made from
  `API_BASE_URL`. The audit log has `connector.account.link_failed` with a reason and no account.
- **"Another member already linked this account."** One account belongs to one member per connection.
  The other member removes their link, or leaves the organization.
- **"Connector key ends soon".** A key with an end does not renew itself. Create a new one at the
  provider and choose Reconnect. The notice comes `CONNECTOR_KEY_EXPIRY_NOTICE_DAYS` (3) before, once
  per person and key.
- **Documents of a deleted connection.** They stay stored, but only owners and admins can open them.
  Delete them on the documents page when they are not needed any more.
- **`remote_revoke_failed` on a disconnect.** The connection is closed in Rudix and its tokens are
  forgotten, but the provider did not answer. Remove Rudix from the connected apps there.
- **A page that is gone from Notion is still in Rudix.** A run stops asking after
  `CONNECTOR_SYNC_MISSING_CHECKS_PER_RUN` missing pages that still exist; the log event
  `connector.sync.missing_items_left` counts the others. Start a full sync again or raise the value.
- `Check connection` on the connector page (`POST /api/v1/connectors/{id}/check`) signs in, lists
  one page, and reads one item without storing it. Use it first.
- Alerts: `RudixConnectorSyncStalled`, `RudixConnectorSyncWaitingLong`,
  `RudixConnectorSyncLoopStopped` (`infra/observability/prometheus/rules/connectors.yml`).

### Cancelling and resuming a large sync

- Cancel from the UI or with `POST /api/v1/connectors/sync-runs/{id}/cancel`. The run
  stops within one cancel-check interval (`CONNECTOR_SYNC_CANCEL_CHECK_ITEMS` items,
  default 50) of the page it is on, keeps every committed page, its counters, and its
  checkpoint, and ends `cancelled`. Documents of committed pages stay and keep
  processing.
- A cancelled run is final. Start a new sync (manual or full resync) when ready: unchanged
  items are cheap (one lookup per page slice), so most of the cost is new and changed
  items.
- A worker restart or crash does not lose progress. The broker redelivers the message (same
  lease owner) or `connectors.sync.reap` re-enqueues the run once its heartbeat is stale;
  either way the run continues from `checkpoint_cursor` with its counters. The page that
  was in flight is rolled back and fetched again; outbox dedupe keys prevent duplicate
  processing messages.
- To stop a run that keeps resuming, cancel it; to stop all syncs of a connection, pause
  or disable its jobs first, then cancel the active run.
- A full sync tombstones unseen items only after its last page. A full sync cancelled
  while paging tombstones nothing; one cancelled during the tombstone phase keeps the
  tombstone batches it already committed (`CONNECTOR_SYNC_TOMBSTONE_BATCH_SIZE` each).

### Scheduled syncs never start

Scheduled connector sync depends on the `beat` service, which enqueues
`connectors.sync.schedule_poll` periodically. If beat is not running, manual syncs still work
but scheduled ones never start.

- Check the service: `docker compose ps beat`.
- Check the log: `docker compose logs beat` should show `beat: Starting...` and
  `Scheduler: Sending due task connector-sync-schedule-poll`.
- Run exactly one beat instance; never scale it.
- Beat alerts (0.8.0): beat enqueues `ops.beat.heartbeat` every
  `BEAT_HEARTBEAT_INTERVAL_SECONDS` (default 60) on the default queue, and each run sets
  `rudix_beat_heartbeat_timestamp_seconds`. `RudixBeatHeartbeatStale` (critical) fires when the
  newest heartbeat is older than 5 minutes for 5 minutes; `RudixBeatHeartbeatMissing` fires
  when worker targets are up but no heartbeat was ever exported for 15 minutes (beat never
  started, or `METRICS_ENABLED` is off on the workers). Either alert means scheduled syncs are
  not being enqueued, or the default pool is not running them: check the beat log first, then
  `worker-default` (`infra/observability/prometheus/rules/beat.yml`).

### OAuth reconnect fails

- Confirm the redirect URI matches the provider configuration.
- Verify the stored OAuth state has not expired.
- Re-run the OAuth connect flow after clearing the existing connection if the
  provider has rotated scopes or changed consent requirements.

### Secret rotation

- Rotate `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY` through the secret manager.
- Update `CONNECTOR_CREDENTIAL_ENCRYPTION_KEY_ID` when the active key changes.
- Reconnect any credentials that cannot be decrypted after the rotation.

### Provider outage

- Use the health endpoint to confirm whether the issue is provider-wide.
- Keep the connector platform enabled only if you need to preserve reads or
  inspect existing state.
- Pause or disable sync jobs for the affected provider if repeated retries are
  causing noise or downstream load.

## Rollback

Rollback should be configuration-first:

1. Set `CONNECTOR_ROLLOUT_STAGE=off`.
2. Keep the feature flag on if you need to inspect the existing data model and
   health signals.
3. Disable or pause sync jobs for the affected provider.
4. Reconnect only after the provider issue or adapter regression is resolved.

If the issue is a provider-specific regression, revert the provider adapter and
rerun the contract suite before re-enabling the rollout stage.
