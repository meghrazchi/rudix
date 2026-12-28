"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { ProtectPage } from "@/components/protect/ProtectShell";
import { Button, DataTable, type TableColumn } from "@/components/ui";
import { listScanPolicies } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import type { ScanPolicy } from "@/lib/schemas/content-protection";
import { useEffectivePermissions } from "@/lib/use-permissions";

const ScanPolicyDialog = dynamic(() =>
  import("@/components/protect/ScanPolicyDialog").then(
    (m) => m.ScanPolicyDialog,
  ),
);

export function ScanPoliciesPage() {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [editing, setEditing] = useState<ScanPolicy | "new" | null>(null);
  const query = useQuery({
    queryKey: protectKeys.scanPolicies,
    queryFn: listScanPolicies,
  });
  const columns: TableColumn<ScanPolicy>[] = [
    {
      id: "name",
      header: t("common.name"),
      cell: (policy) => <span className="break-words">{policy.name}</span>,
    },
    {
      id: "action",
      hideOnPhone: true,
      header: t("policies.action"),
      cell: (policy) => t(`scanAction.${policy.action}`),
    },
    {
      id: "scope",
      hideOnPhone: true,
      header: t("scan.scope"),
      cell: (policy) => t(`scanScope.${policy.scope}`),
    },
    {
      id: "enabled",
      header: t("issues.status"),
      cell: (policy) => t(policy.enabled ? "common.on" : "common.off"),
    },
  ];
  return (
    <ProtectPage
      page="scanPolicies"
      description={t("scan.description")}
      actions={
        canManage ? (
          <Button variant="primary" onClick={() => setEditing("new")}>
            {t("policies.create")}
          </Button>
        ) : null
      }
    >
      {query.data && !query.data.enforced ? (
        <Notice tone="warning">{t("scan.notEnforced")}</Notice>
      ) : null}
      <DataTable
        label={t("nav.scanPolicies")}
        columns={columns}
        columnChoice={false}
        rows={query.data?.items ?? []}
        rowId={(policy) => policy.id}
        onRowOpen={canManage ? setEditing : undefined}
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("policies.empty")}
        emptyDescription={t("scan.emptyDescription")}
      />
      {editing ? (
        <ScanPolicyDialog
          policy={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </ProtectPage>
  );
}
