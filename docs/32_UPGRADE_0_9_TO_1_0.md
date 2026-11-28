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

## Configuration changes

<!-- v100-A1 -->
- Delete `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` from every env file and secret
  store. Both were removed in `1.0.0`; a value still set is ignored and logs the startup warning
  `settings.removed_setting_present` (name only).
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
- Rebuild the backend image: `1.0.0` adds one backend dependency, `signxml==5.3.0` (SAML
  signature verification). Its dependencies (`lxml`, `cryptography`, `certifi`) were already
  locked, so no other package changes; the Dockerfile installs it from the hashed `uv.lock`
  (`uv sync --frozen`), and a development checkout needs `cd backend && make install`. An image
  built before this release cannot verify SAML responses.
- SAML behaviour: every 0.9.0 check is unchanged. In addition, a response with a `ds:Signature`
  anywhere other than directly under the Response or the Assertion is refused with the generic
  `400 invalid_saml_response` (audit reason `saml_signature_unexpected`). Configured IdP
  certificates stay pinned keys: an expired certificate still verifies, as in 0.9.0; rotate by
  configuring the new certificate next to the old one.
- New, optional: `SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS` (default `true`). Behaviour change:
  when an organisation's IdP signs in a member whose account belongs to another organisation
  (the user's home organisation, `users.organization_id`), that session now works only in the
  organisation whose SSO opened it, and it cannot enrol or remove MFA, regenerate recovery
  codes, or delete the account; those requests answer `403 sso_session_scope`. Such a member
  signs in with their own account (password or their home organisation's SSO) to use other
  organisations. Sessions opened by the home organisation's IdP and password sessions are
  unchanged. `false` restores the 0.9.0 behaviour; watch
  `rudix_auth_sso_session_scope_refusals_total` after the upgrade.
- Behaviour change: when two refreshes with the same refresh token run at the same time, the one
  that loses the rotation now answers `403 Refresh token reuse detected` and signs the user out
  everywhere, like a refresh with an already rotated token. A client that refreshes once at a
  time is unaffected.
- New, optional: `TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET` (default `true`). Behaviour
  change (security fix B2-13): `POST /team/members/{member_id}/set-password` now answers
  `403 foreign_identity` when the member's account belongs to another organisation (its home,
  `users.organization_id`); the password is global, so only the home organisation's
  administrators may set it. Refusals are audited (`team.member.password_set.refused`) and
  counted (`rudix_team_foreign_identity_refusals_total`). `false` restores the 0.9.0 behaviour
  and is not recommended.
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
### Security review fixes (C1)

No migration, setting, or API shape changes. Check these after the upgrade:

- **Webhook receivers.** Test deliveries resolve the receiver host and refuse it when any
  address is not public (private, loopback, link-local and metadata, carrier-grade NAT,
  unique-local, IPv4-in-IPv6 forms), connect to the checked address, and never follow
  redirects. A receiver on an internal network, or behind a name that resolves to one, now
  fails with `Delivery blocked: The URL must point to a public host.` Ports below 1024 other
  than 80 and 443 are refused on create and update. Expose such receivers through a public
  endpoint. Refusals are counted in `rudix_egress_guard_blocked_total{target,reason}`.
- **Teams replies.** The reply goes only to a public `https` `serviceUrl` (checked and
  pinned the same way); anything else is logged as `delivery_target_blocked`.
- **Agent and MCP document tools.** They apply the document policy (grants, denies,
  collections, connector ACLs) for members, as the web app does; an integration that read a
  document the member cannot see in the UI now gets `authorization_failed`, and grounded
  answers without `document_ids` leave such documents out. For members,
  `search_documents.total` counts the visible rows of the page; page on the new
  `has_more` flag instead of comparing `offset` with `total`.
- **Graph context.** Graph-expanded chunks pass the citation filter; answers for members no
  longer draw on documents they cannot cite.
- **DOCX uploads and connector files.** Archives whose declared expansion exceeds the limits
  in docs/11 ("DOCX expansion limits") are refused with `400`; watch
  `rudix_upload_archive_limit_rejections_total{reason}` for false positives. Connector files
  whose malware scan fails are no longer stored when the scan policy is fail-closed
  (`MALWARE_SCAN_REQUIRED=true` in production); they are retried on their next change.
- **Strict RLS.** Invitation acceptance and the browser OAuth callback bind their tenant
  (`rudix_rls_resolved_tenant_bindings_total{path="invitation_accept"|"connector_oauth_callback"}`);
  the known gaps before `strict` in docs/22 are closed.
- **Agent tool budgets.** `AGENT_TOOL_MAX_INPUT_BYTES` now measures the raw tool arguments.
  Runs that passed very long questions through a tool may now get `budget_exceeded`;
  raise the setting if that was intended.
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
- 2026-11-28: B1 configuration changes and the two migrations.
