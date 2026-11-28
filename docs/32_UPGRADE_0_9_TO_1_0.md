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
<!-- v100-B2 -->
<!-- v100-D2 -->
<!-- v100-A3 cumulative -->

## Database migrations

<!-- v100-B1 -->
<!-- v100-D1 -->
<!-- v100-A3 cumulative -->

## Removed behaviour

<!-- v100-A1 -->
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
