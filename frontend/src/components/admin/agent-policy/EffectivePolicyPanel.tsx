"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { roleKey } from "@/components/admin/team/teamShared";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getEffectivePolicyForRun,
  type ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";
import { queryKeys } from "@/lib/api/query";

/** The tool rules of the organization, next to a task that ran under them. */
export function EffectivePolicyPanel({ runId }: { runId: string }) {
  const t = useTranslations("adminAgents");
  const tTeam = useTranslations("adminTeam");
  const query = useQuery({
    queryKey: queryKeys.admin.agentPolicyEffective(runId),
    queryFn: () => getEffectivePolicyForRun(runId),
    staleTime: 60_000,
  });
  const columns = useMemo<TableColumn<ToolPolicyOverrideState>[]>(
    () => [
      {
        id: "name",
        header: t("tool"),
        cell: (tool) => <span dir="ltr">{tool.tool_name}</span>,
      },
      {
        id: "status",
        header: t("status"),
        cell: (tool) => t(tool.enabled ? "on" : "off"),
      },
      {
        id: "approval",
        header: t("asksFirst"),
        cell: (tool) => t(tool.approval_required ? "yes" : "no"),
      },
      {
        id: "roles",
        header: t("roles"),
        cell: (tool) =>
          tool.required_roles.map((role) => tTeam(roleKey(role))).join(", "),
      },
      {
        id: "calls",
        header: t("calls"),
        align: "end",
        cell: (tool) => tool.max_calls_per_run,
      },
    ],
    [t, tTeam],
  );
  return (
    <section className="space-y-3">
      <p className="text-app-ink-muted text-sm">{t("rulesNow")}</p>
      <DataTable
        label={t("toolsTitle")}
        columns={columns}
        rows={query.data?.resolved_tools ?? []}
        rowId={(tool) => tool.tool_name}
        columnChoice={false}
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("noTools")}
      />
    </section>
  );
}
