"use client";

import { useQuery } from "@tanstack/react-query";

import {
  getEffectivePolicyForRun,
  type EffectivePolicyResponse,
} from "@/lib/api/admin-agent-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

export function EffectivePolicyPanel({ runId }: { runId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: queryKeys.admin.agentPolicyEffective(runId),
    queryFn: () => getEffectivePolicyForRun(runId),
    staleTime: 60_000,
  });

  if (isLoading) {
    return (
      <div className="border-app-border bg-app-surface text-app-ink-muted rounded-lg border p-4 text-sm">
        Loading policy…
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border p-4 text-sm">
        {error ? getApiErrorMessage(error) : "Policy not available"}
      </div>
    );
  }

  return <EffectivePolicyView data={data} />;
}

function EffectivePolicyView({ data }: { data: EffectivePolicyResponse }) {
  const budget = data.org_budget;

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-4">
      <h3 className="text-app-ink text-sm font-semibold">
        Effective policy at run time
      </h3>
      {data.snapshot_recorded_at && (
        <p className="text-app-ink-muted mt-0.5 text-[13px]">
          Captured at {new Date(data.snapshot_recorded_at).toLocaleString()}
        </p>
      )}

      {budget && (
        <div className="mt-3">
          <p className="text-app-ink-muted text-[13px] font-semibold">
            Org budget limits
          </p>
          <div className="mt-1.5 grid gap-1.5 text-[13px] sm:grid-cols-2 xl:grid-cols-4">
            <BudgetRow label="Max steps" value={budget.max_steps} />
            <BudgetRow
              label="Max tool calls"
              value={budget.max_tool_calls_per_run}
            />
            <BudgetRow
              label="Max total tokens"
              value={budget.max_total_tokens}
            />
            <BudgetRow
              label="Max cost (USD)"
              value={budget.max_total_cost_usd}
            />
          </div>
        </div>
      )}

      {data.resolved_tools.length > 0 && (
        <div className="mt-4">
          <p className="text-app-ink-muted text-[13px] font-semibold">
            Tool policies
          </p>
          <div className="mt-1.5 overflow-x-auto">
            <table className="w-full text-[13px]">
              <thead>
                <tr className="border-app-border text-app-ink-muted border-b text-[13px]">
                  <th className="py-1.5 text-start">Tool</th>
                  <th className="py-1.5 text-start">Enabled</th>
                  <th className="py-1.5 text-start">Approval</th>
                  <th className="py-1.5 text-start">Roles</th>
                  <th className="py-1.5 text-start">Max calls</th>
                </tr>
              </thead>
              <tbody>
                {data.resolved_tools.map((tool) => (
                  <tr
                    key={tool.tool_name}
                    className="border-app-border border-b last:border-0"
                  >
                    <td className="text-app-ink py-1.5 pe-3 font-mono">
                      {tool.tool_name}
                    </td>
                    <td className="py-1.5 pe-3">
                      <span
                        className={`inline-block h-2 w-2 rounded-full ${
                          tool.enabled ? "bg-app-success" : "bg-app-danger"
                        }`}
                      />
                    </td>
                    <td className="text-app-ink-muted py-1.5 pe-3">
                      {tool.approval_required ? "Yes" : "No"}
                    </td>
                    <td className="text-app-ink-muted py-1.5 pe-3">
                      {tool.required_roles.join(", ")}
                    </td>
                    <td className="text-app-ink-muted py-1.5">
                      {tool.max_calls_per_run}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

function BudgetRow({
  label,
  value,
}: {
  label: string;
  value: number | null | undefined;
}) {
  return (
    <div className="border-app-border flex items-center justify-between rounded-lg border px-2.5 py-1.5">
      <span className="text-app-ink-muted">{label}</span>
      <span className="text-app-ink font-semibold">
        {value != null ? (
          value
        ) : (
          <span className="text-app-ink-subtle">unlimited</span>
        )}
      </span>
    </div>
  );
}
