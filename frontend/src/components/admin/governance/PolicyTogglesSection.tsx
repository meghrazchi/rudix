import type { GovernancePolicyState } from "@/lib/api/admin-governance";

export function PolicyTogglesSection({
  policy,
  selectedSideEffectTools,
  sideEffectAck,
  onTogglePolicyBoolean,
  onSideEffectAckChange,
}: {
  policy: GovernancePolicyState;
  selectedSideEffectTools: string[];
  sideEffectAck: boolean;
  onTogglePolicyBoolean: (
    key:
      | "agentic_mode_enabled"
      | "mcp_exposure_enabled"
      | "allow_side_effect_tools",
    value: boolean,
  ) => void;
  onSideEffectAckChange: (checked: boolean) => void;
}) {
  return (
    <article className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">Policy toggles</h2>
      <div className="mt-3 space-y-3">
        <label className="border-app-border flex items-center justify-between rounded-lg border p-3">
          <span className="text-app-ink text-sm font-medium">
            Enable agentic mode
          </span>
          <input
            type="checkbox"
            checked={policy.agentic_mode_enabled}
            onChange={(event) =>
              onTogglePolicyBoolean(
                "agentic_mode_enabled",
                event.target.checked,
              )
            }
          />
        </label>
        <label className="border-app-border flex items-center justify-between rounded-lg border p-3">
          <span className="text-app-ink text-sm font-medium">
            Allow MCP exposure for this organization
          </span>
          <input
            type="checkbox"
            checked={policy.mcp_exposure_enabled}
            onChange={(event) =>
              onTogglePolicyBoolean(
                "mcp_exposure_enabled",
                event.target.checked,
              )
            }
          />
        </label>
        <label className="border-app-border flex items-center justify-between rounded-lg border p-3">
          <span className="text-app-ink text-sm font-medium">
            Allow side-effect tools
          </span>
          <input
            type="checkbox"
            checked={policy.allow_side_effect_tools}
            onChange={(event) =>
              onTogglePolicyBoolean(
                "allow_side_effect_tools",
                event.target.checked,
              )
            }
          />
        </label>
        {selectedSideEffectTools.length > 0 ? (
          <label className="border-app-warning bg-app-warning-soft text-app-warning flex items-start gap-2 rounded-lg border p-3 text-sm">
            <input
              type="checkbox"
              checked={sideEffectAck}
              onChange={(event) => onSideEffectAckChange(event.target.checked)}
            />
            <span>
              I acknowledge side-effect tools can modify data and should be
              protected by approvals.
            </span>
          </label>
        ) : null}
      </div>
    </article>
  );
}
