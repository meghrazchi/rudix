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
- Delete `CHAT_WS_ALLOW_QUERY_TOKEN` and `CHAT_PIPELINE_V2` from every env file and secret
  store. Both were removed in `1.0.0`; a value still set is ignored and logs the startup warning
  `settings.removed_setting_present` (name only).
<!-- v100-B1 -->
<!-- v100-B2 -->
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Database migrations

<!-- v100-B1 -->
<!-- v100-D1 -->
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
- Nothing public is removed by the contract review. `filename_query` (`GET /documents`) and
  `name_query` (`GET /collections`) keep working as deprecated aliases of `search` for all of
  `/api/v1`; responses to them carry `Deprecation` and `Link` headers (docs/29 "Deprecated
  parameters"). Integrators may switch to `search` at any time.
- API keys and service-account tokens now need `collections:read` to call
  `GET /collections` and `GET /collections/{collection_id}/documents` (no scope covered
  collections before).
<!-- v100-A3 cumulative -->

## After the upgrade

<!-- v100-A2 -->
- Integrators that call collection operations with an API key or service-account token add
  the scope `collections:read` (reads) or `collections:write` (also changes; API keys only,
  since changes record the acting user) under Admin -> API keys or Admin -> Service accounts.
  Integrations that used a signed-in user's token keep working unchanged.
- Watch `rudix_deprecated_parameter_requests_total{route,parameter}` to find callers that
  still send `filename_query` or `name_query`.
<!-- v100-C1 -->
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Change Notes

- 2026-11-28: skeleton created (`1.0.0`, S1).
