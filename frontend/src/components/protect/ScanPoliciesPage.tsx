"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  Badge,
  Card,
  Note,
  PRIMARY_BUTTON,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { EmptyState } from "@/components/states/EmptyState";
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
  const common = useTranslations("common");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [editing, setEditing] = useState<ScanPolicy | "new" | null>(null);
  const query = useQuery({
    queryKey: protectKeys.scanPolicies,
    queryFn: listScanPolicies,
  });
  return (
    <Card
      title={t("nav.scanPolicies")}
      description={t("scan.description")}
      action={
        canManage ? (
          <button
            type="button"
            className={PRIMARY_BUTTON}
            onClick={() => setEditing("new")}
          >
            {t("policies.create")}
          </button>
        ) : null
      }
    >
      <QueryView query={query}>
        {(data) => (
          <div className="space-y-4">
            {data.enforced ? null : <Note>{t("scan.notEnforced")}</Note>}
            {data.items.length === 0 ? (
              <EmptyState
                title={t("policies.empty")}
                description={t("scan.emptyDescription")}
              />
            ) : (
              <ul className="divide-app-border divide-y">
                {data.items.map((policy) => (
                  <li
                    key={policy.id}
                    className="flex flex-wrap items-center justify-between gap-3 py-3"
                  >
                    <div className="min-w-0">
                      <p className="font-semibold break-words">{policy.name}</p>
                      <p className="text-app-ink-muted text-sm">
                        {t(`scanAction.${policy.action}`)},{" "}
                        {t(`scanScope.${policy.scope}`)}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge>
                        {policy.enabled ? t("common.on") : t("common.off")}
                      </Badge>
                      {canManage ? (
                        <button
                          type="button"
                          className={SECONDARY_BUTTON}
                          aria-label={t("common.editNamed", {
                            name: policy.name,
                          })}
                          onClick={() => setEditing(policy)}
                        >
                          {common("edit")}
                        </button>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </QueryView>
      {editing ? (
        <ScanPolicyDialog
          policy={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Card>
  );
}
