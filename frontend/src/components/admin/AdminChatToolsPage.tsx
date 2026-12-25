"use client";

import { useQuery } from "@tanstack/react-query";

import { getChatToolsAvailability } from "@/lib/api/admin-chat-tools";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";

function StatusBadge({ available }: { available: boolean }) {
  if (available) {
    return (
      <span className="text-app-ink-muted inline-flex items-center text-[13px] font-semibold">
        Available
      </span>
    );
  }
  return (
    <span className="text-app-danger inline-flex items-center text-[13px] font-semibold">
      Unavailable
    </span>
  );
}

export function AdminChatToolsPage() {
  const { state } = useAuthSession();
  const session = state.status === "authenticated" ? state.session : null;
  const role = session?.role ?? null;
  const canView = canViewAdminUsage(role);

  const { data, isLoading, error } = useQuery({
    queryKey: queryKeys.admin.chatToolsAvailability,
    queryFn: getChatToolsAvailability,
    enabled: canView,
    staleTime: 30_000,
  });

  if (!canView) {
    return <ForbiddenState />;
  }

  if (isLoading) {
    return <LoadingState />;
  }

  if (error) {
    if (isForbiddenError(error)) return <ForbiddenState />;
    return <ErrorState description="Failed to load chat tool availability." />;
  }

  if (!data) {
    return <EmptyState description="No tool availability data." />;
  }

  return (
    <div className="space-y-6 p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-app-ink text-xl font-semibold">
            Chat Tool Availability
          </h1>
          <p className="text-app-ink-subtle mt-1 text-sm">
            Permission-aware tools the chat pipeline can use. Disable tools per
            organisation via{" "}
            <span className="font-mono text-[13px]">
              PUT /admin/agent-policy/tools/&#123;name&#125;
            </span>
            .
          </p>
        </div>
        <div className="border-app-border bg-app-subtle flex shrink-0 items-center gap-2 rounded border px-3 py-1.5">
          <span className="text-app-ink-subtle text-[13px]">Orchestration</span>
          {data.feature_enabled ? (
            <span className="text-app-ink-muted inline-flex text-[13px] font-semibold">
              ON
            </span>
          ) : (
            <span className="text-app-ink-muted inline-flex text-[13px] font-semibold">
              OFF
            </span>
          )}
        </div>
      </div>

      {!data.feature_enabled ? (
        <div className="border-app-warning bg-app-warning-soft text-app-warning rounded border px-4 py-3 text-sm">
          Adaptive tool orchestration is disabled (
          <code className="text-[13px]">
            FEATURE_ENABLE_CHAT_TOOL_ORCHESTRATION=false
          </code>
          ). Enable it to activate permission-aware tool selection in the chat
          pipeline.
        </div>
      ) : null}

      <div className="border-app-border overflow-x-auto rounded border">
        <table className="w-full text-sm">
          <thead className="bg-app-subtle">
            <tr className="text-app-ink-subtle text-start text-[13px] font-semibold">
              <th className="px-4 py-3 pe-4">Tool</th>
              <th className="px-4 py-3 pe-4">Required permission</th>
              <th className="px-4 py-3 pe-4">Required roles</th>
              <th className="px-4 py-3 pe-4">Feature flag</th>
              <th className="px-4 py-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-app-border divide-y px-4">
            {data.tools.map((tool) => (
              <tr key={tool.name} className="hover:bg-app-subtle">
                <td className="px-4 py-3 align-top">
                  <div className="text-app-ink font-mono text-[13px]">
                    {tool.name}
                  </div>
                  <div className="text-app-ink-subtle mt-0.5 text-[13px]">
                    {tool.purpose}
                  </div>
                </td>
                <td className="px-4 py-3 align-top">
                  <code className="bg-app-subtle text-app-ink rounded px-1 py-0.5 text-[13px]">
                    {tool.required_permission}
                  </code>
                </td>
                <td className="px-4 py-3 align-top">
                  <div className="flex flex-wrap gap-1">
                    {tool.required_roles.map((r) => (
                      <span
                        key={r}
                        className="bg-app-muted text-app-ink-muted inline-flex rounded px-1.5 py-0.5 text-[13px]"
                      >
                        {r}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="text-app-ink-muted px-4 py-3 align-top text-[13px]">
                  {tool.feature_flag ?? (
                    <span className="text-app-ink-subtle italic">none</span>
                  )}
                </td>
                <td className="px-4 py-3 align-top">
                  <div className="flex flex-col items-start gap-1">
                    <StatusBadge available={tool.available} />
                    {!tool.feature_available ? (
                      <span className="text-app-danger text-[13px]">
                        Feature disabled
                      </span>
                    ) : !tool.org_policy_enabled ? (
                      <span className="text-app-danger text-[13px]">
                        Disabled by policy
                      </span>
                    ) : null}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
