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
import { getProtectSettings, listAiPolicies } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import type { AiPolicy } from "@/lib/schemas/ai-security";
import { useEffectivePermissions } from "@/lib/use-permissions";

const PolicyDialog = dynamic(() =>
  import("@/components/protect/PolicyDialog").then((m) => m.PolicyDialog),
);

export function PoliciesPage() {
  const t = useTranslations("protect");
  const common = useTranslations("common");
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

  return (
    <Card
      title={t("nav.policies")}
      description={t("policies.description")}
      action={
        canManage && query.data ? (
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
            {settings.data && !settings.data.monitoring_enabled ? (
              <Note>{t("insights.monitoringOff")}</Note>
            ) : null}
            {data.inline_guard_enabled ? null : (
              <Note>{t("policies.guardOff")}</Note>
            )}
            {data.items.length === 0 ? (
              <EmptyState title={t("policies.empty")} />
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
                        {t(`detector.${policy.detector}`)},{" "}
                        {t(`action.${policy.action}`)}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge tone={policy.severity}>
                        {t(`severity.${policy.severity}`)}
                      </Badge>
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
            {editing ? (
              <PolicyDialog
                policy={editing === "new" ? null : editing}
                list={data}
                onClose={() => setEditing(null)}
              />
            ) : null}
          </div>
        )}
      </QueryView>
    </Card>
  );
}
