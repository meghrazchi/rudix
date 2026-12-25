"use client";

import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Disclosure, Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { useAccessWords } from "@/components/admin/permissions/permissionsShared";
import { SectionState } from "@/components/ui/SectionState";
import {
  getPermissionsAccessCharts,
  getPermissionsAccessSummary,
} from "@/lib/api/permissions-access";
import { queryKeys } from "@/lib/api/query";
import type { PermissionsAccessSummary } from "@/lib/schemas/permissions-access";

/** Numbers that ask for a look as soon as they are above zero. */
const TO_CHECK = [
  ["broadAccessUsers", "broad_access_users"],
  ["permissionConflicts", "permission_conflicts_open"],
  ["orphanedGrants", "orphaned_grants"],
  ["expiredGrants", "expired_active_grants"],
  ["connectorAclMismatches", "connector_acl_mismatches"],
  ["unauthorizedAttempts", "unauthorized_access_attempts"],
] as const satisfies readonly (readonly [
  string,
  keyof PermissionsAccessSummary,
])[];

/** What stands out in the report, and all numbers on demand. */
export function AccessNumbers() {
  const t = useTranslations("adminPermissionsAccess");
  const { resourceName } = useAccessWords();
  const summaryQuery = useQuery({
    queryKey: queryKeys.admin.permissionsAccessSummary(),
    queryFn: () => getPermissionsAccessSummary(),
  });
  const chartsQuery = useQuery({
    queryKey: queryKeys.admin.permissionsAccessCharts(),
    queryFn: () => getPermissionsAccessCharts(),
  });
  const summary = summaryQuery.data;
  const charts = chartsQuery.data;
  const findings = summary
    ? TO_CHECK.filter(([, field]) => summary[field] > 0)
    : [];
  return (
    <div className="space-y-4">
      <SectionState
        isLoading={summaryQuery.isLoading}
        error={summaryQuery.error}
        onRetry={() => void summaryQuery.refetch()}
      >
        {summary ? (
          <Section title={t("toCheck")}>
            {findings.length === 0 ? (
              <p className="text-app-ink-muted text-sm">
                {t("nothingToCheck")}
              </p>
            ) : (
              <ul className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
                {findings.map(([key, field]) => (
                  <li key={key}>
                    <StateText
                      tone="warning"
                      label={`${t(`metrics.${key}`)}: ${summary[field]}`}
                    />
                  </li>
                ))}
              </ul>
            )}
          </Section>
        ) : null}
      </SectionState>
      <Disclosure label={t("allNumbers")}>
        <div className="space-y-8">
          {summary ? (
            <Facts
              columns={3}
              items={[
                {
                  label: t("metrics.totalUsers"),
                  value: summary.total_users,
                },
                {
                  label: t("metrics.adminUsers"),
                  value: summary.admin_users,
                },
                {
                  label: t(
                    summary.external_users_is_heuristic
                      ? "metrics.externalUsersHeuristic"
                      : "metrics.externalUsers",
                  ),
                  value: summary.external_users,
                },
                {
                  label: t("metrics.resourcesWithoutOwner"),
                  value: summary.resources_without_owner,
                },
                ...TO_CHECK.map(([key, field]) => ({
                  label: t(`metrics.${key}`),
                  value: summary[field],
                })),
              ]}
            />
          ) : null}
          <SectionState
            isLoading={chartsQuery.isLoading}
            error={chartsQuery.error}
            onRetry={() => void chartsQuery.refetch()}
          >
            {charts ? (
              <div className="grid gap-x-12 gap-y-8 md:grid-cols-2">
                <Rows
                  title={t("charts.usersByRole")}
                  rows={charts.users_by_role.map((row) => [
                    row.role,
                    row.count,
                  ])}
                />
                <Rows
                  title={t("charts.accessDistribution")}
                  rows={charts.access_distribution.map((row) => [
                    t(`accessSource.${row.access_source}`),
                    row.count,
                  ])}
                />
                <Rows
                  title={t("charts.conflictsByResourceType")}
                  rows={charts.conflicts_by_resource_type.map((row) => [
                    resourceName(row.resource_type),
                    row.count,
                  ])}
                />
                <Rows
                  title={t("charts.failedAccessAttempts")}
                  rows={charts.failed_access_attempts.map((row) => [
                    row.date,
                    row.count,
                  ])}
                />
                <Rows
                  title={t("charts.broadAccessUsers")}
                  rows={charts.broad_access_users.map((user) => [
                    `${user.name} (${user.email})`,
                    user.reason,
                  ])}
                />
              </div>
            ) : null}
          </SectionState>
        </div>
      </Disclosure>
    </div>
  );
}

function Rows({
  title,
  rows,
}: {
  title: string;
  rows: readonly (readonly [string, ReactNode])[];
}) {
  const t = useTranslations("adminPermissionsAccess");
  return (
    <Section title={title}>
      {rows.length === 0 ? (
        <p className="text-app-ink-subtle text-sm">{t("charts.empty")}</p>
      ) : (
        <dl className="border-app-border border-t text-sm">
          {rows.map(([label, value]) => (
            <div
              key={label}
              className="border-app-border flex justify-between gap-4 border-b py-2"
            >
              <dt className="text-app-ink-muted min-w-0 break-words">
                {label}
              </dt>
              <dd className="text-app-ink text-end">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </Section>
  );
}
