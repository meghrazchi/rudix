import type { GovernanceMcpStatus } from "@/lib/api/admin-governance";
import { EmptyState } from "@/components/states/EmptyState";

export function McpStatusSection({
  status,
}: {
  status: GovernanceMcpStatus | undefined;
}) {
  return (
    <article className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">MCP endpoint</h2>
      {status ? (
        <dl className="mt-3 grid grid-cols-[1fr_auto] gap-x-3 gap-y-2 text-sm">
          <dt className="text-app-ink-muted font-medium">MCP feature flag</dt>
          <dd className="text-app-ink font-semibold">
            {status.feature_enable_mcp ? "Enabled" : "Disabled"}
          </dd>
          <dt className="text-app-ink-muted font-medium">Transport</dt>
          <dd className="text-app-ink font-semibold">{status.mcp_transport}</dd>
          <dt className="text-app-ink-muted font-medium">Endpoint</dt>
          <dd className="text-app-ink font-semibold">
            {status.mcp_http_host}:{status.mcp_http_port}
            {status.mcp_http_path}
          </dd>
          <dt className="text-app-ink-muted font-medium">Auth required</dt>
          <dd className="text-app-ink font-semibold">
            {status.mcp_auth_required ? "Yes" : "No"}
          </dd>
          <dt className="text-app-ink-muted font-medium">Rate limit</dt>
          <dd className="text-app-ink font-semibold">
            {status.mcp_rate_limit_enabled ? "Enabled" : "Disabled"}
          </dd>
          <dt className="text-app-ink-muted font-medium">
            External connectors
          </dt>
          <dd className="text-app-ink font-semibold">
            {status.feature_enable_external_mcp_connectors
              ? `Enabled (${status.configured_global_external_servers} global)`
              : "Disabled"}
          </dd>
        </dl>
      ) : (
        <EmptyState
          title="MCP status unavailable"
          description="No MCP status payload was returned by the backend."
          compact
        />
      )}
    </article>
  );
}
