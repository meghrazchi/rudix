"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { SeverityBadge } from "@/components/protect/parts";
import { ProtectPage } from "@/components/protect/ProtectShell";
import { Button, DataTable, type TableColumn } from "@/components/ui";
import { getProtectSettings, listAiPolicies } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import type { AiPolicy } from "@/lib/schemas/ai-security";
import { useEffectivePermissions } from "@/lib/use-permissions";

const PolicyDialog = dynamic(() =>
  import("@/components/protect/PolicyDialog").then((m) => m.PolicyDialog),
);

export function PoliciesPage() {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [editing, setEditing] = useState<AiPolicy | "new" | null>(null);
  const query = useQuery({
    queryKey: protectKeys.policies,
    queryFn: listAiPolicies,
  });
  const settings = useQuery({
    queryKey: protectKeys.settings,
    queryFn: getProtectSettings,
  });
  const columns: TableColumn<AiPolicy>[] = [
    {
      id: "name",
      header: t("common.name"),
      cell: (policy) => <span className="break-words">{policy.name}</span>,
    },
    {
      id: "detector",
      hideOnPhone: true,
      header: t("policies.detector"),
      cell: (policy) => t(`detector.${policy.detector}`),
    },
    {
      id: "action",
      hideOnPhone: true,
      header: t("policies.action"),
      cell: (policy) => t(`action.${policy.action}`),
    },
    {
      id: "severity",
      header: t("issues.severity"),
      cell: (policy) => <SeverityBadge severity={policy.severity} />,
    },
    {
      id: "enabled",
      header: t("issues.status"),
      cell: (policy) => t(policy.enabled ? "common.on" : "common.off"),
    },
  ];

  return (
    <ProtectPage
      page="policies"
      description={t("policies.description")}
      actions={
        canManage && query.data ? (
          <Button variant="primary" onClick={() => setEditing("new")}>
            {t("policies.create")}
          </Button>
        ) : null
      }
    >
      {settings.data && !settings.data.monitoring_enabled ? (
        <Notice tone="warning">{t("insights.monitoringOff")}</Notice>
      ) : null}
      {query.data && !query.data.inline_guard_enabled ? (
        <Notice tone="warning">{t("policies.guardOff")}</Notice>
      ) : null}
      <DataTable
        label={t("nav.policies")}
        columns={columns}
        columnChoice={false}
        rows={query.data?.items ?? []}
        rowId={(policy) => policy.id}
        onRowOpen={canManage ? setEditing : undefined}
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("policies.empty")}
      />
      {editing && query.data ? (
        <PolicyDialog
          policy={editing === "new" ? null : editing}
          list={query.data}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </ProtectPage>
  );
}
