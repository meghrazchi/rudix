"use client";

import { type MCPStatusResponse } from "@/lib/api/mcp";

export const MCP_DOC_CAPABILITIES = [
  "documents.read",
  "documents.chunks.read",
  "documents.summary.read",
  "documents.compare.read",
  "pipeline.read",
  "chat.answer",
];

export function ToggleSwitch({
  checked,
  onChange,
  disabled,
  id,
  ariaLabel,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
  id: string;
  ariaLabel?: string;
}) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      onClick={() => !disabled && onChange(!checked)}
      disabled={disabled}
      className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors disabled:opacity-50 ${
        checked ? "bg-app-accent" : "bg-app-subtle"
      }`}
    >
      <span
        className={`bg-app-surface inline-block h-4 w-4 transform rounded-full transition-transform ${
          checked ? "translate-x-6" : "translate-x-1"
        }`}
      />
    </button>
  );
}

export function StatusBadge({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ${
        ok
          ? "bg-app-subtle text-app-success"
          : "bg-app-danger-soft text-app-danger"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-app-success" : "bg-app-danger"}`}
      />
      {label}
    </span>
  );
}

export function MCPStatusCard({ status }: { status: MCPStatusResponse }) {
  const allOk = status.failed_dependencies.length === 0;

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-app-ink text-base font-semibold">Server status</h2>
        <StatusBadge ok={allOk} label={allOk ? "Healthy" : "Degraded"} />
      </div>

      <div className="mb-4 grid grid-cols-2 gap-4 text-sm sm:grid-cols-3">
        <div>
          <p className="text-app-ink-muted text-[13px]">Feature flag</p>
          <StatusBadge
            ok={status.feature_enabled}
            label={status.feature_enabled ? "Enabled" : "Disabled"}
          />
        </div>
        <div>
          <p className="text-app-ink-muted text-[13px]">Auth required</p>
          <StatusBadge
            ok={status.auth_required}
            label={status.auth_required ? "Bearer auth" : "No auth"}
          />
        </div>
        <div>
          <p className="text-app-ink-muted text-[13px]">Transport</p>
          <code className="bg-app-subtle text-app-ink rounded px-1.5 py-0.5 text-[13px]">
            {status.transport}
          </code>
        </div>
        <div>
          <p className="text-app-ink-muted text-[13px]">Server name</p>
          <p className="text-app-ink font-medium">{status.server_name}</p>
        </div>
        <div>
          <p className="text-app-ink-muted text-[13px]">Endpoint</p>
          <code className="bg-app-subtle text-app-ink rounded px-1.5 py-0.5 text-[13px]">
            :{status.http_port}
            {status.http_path}
          </code>
        </div>
        <div>
          <p className="text-app-ink-muted text-[13px]">Rate limit</p>
          <p className="text-app-ink">
            {status.rate_limit_enabled
              ? `${status.rate_limit_requests} req / ${status.rate_limit_window_seconds}s`
              : "Disabled"}
          </p>
        </div>
      </div>

      {!status.feature_enabled && (
        <div className="border-app-warning bg-app-warning-soft text-app-warning rounded-lg border p-3 text-sm">
          MCP is disabled at the server level via the{" "}
          <code className="font-mono text-[13px]">FEATURE_ENABLE_MCP</code>{" "}
          environment variable. Set it to{" "}
          <code className="font-mono text-[13px]">true</code> and restart to
          activate the MCP server.
        </div>
      )}
      {!status.auth_required && (
        <div className="border-app-danger bg-app-danger-soft text-app-danger mt-2 rounded-lg border p-3 text-sm">
          Bearer authentication is disabled. This should only be used in
          development environments.
        </div>
      )}
    </section>
  );
}

export const MCP_ROLES = ["owner", "admin", "member", "viewer"] as const;
