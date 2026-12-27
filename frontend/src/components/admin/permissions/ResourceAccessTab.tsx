"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { usePeople } from "@/components/admin/insights/use-people";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { AccessRuleDialog } from "@/components/admin/permissions/AccessRuleDialog";
import {
  RESOURCE_TYPES,
  useAccessWords,
} from "@/components/admin/permissions/permissionsShared";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlPage, useUrlState } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listResourceDenies,
  listResourceGrants,
  revokeResourceDeny,
  revokeResourceGrant,
  type ResourceAccessEntry,
} from "@/lib/api/permissions";
import { queryKeys } from "@/lib/api/query";

const STATUSES = ["active", "revoked", "expired"] as const;
const PRINCIPALS = new Set(["user", "team", "group", "role"]);
const ruleId = (rule: ResourceAccessEntry) => rule.id;

/** Rules for single resources that allow (grant) or block (deny) an action. */
export function ResourceAccessTab({
  kind,
  canManage,
}: {
  kind: "grant" | "deny";
  canManage: boolean;
}) {
  const t = useTranslations("adminPermissions");
  const { resourceName, actionName } = useAccessWords();
  const { nameOf } = usePeople();
  const ruleName = (rule: ResourceAccessEntry) =>
    rule.principal_label ??
    (rule.principal_type === "user"
      ? nameOf(rule.principal_value)
      : rule.principal_value);
  const queryClient = useQueryClient();
  const [resourceType, setResourceType] = useUrlState<string>(
    `${kind}_resource`,
    "",
    RESOURCE_TYPES,
  );
  // The list starts with the rules in force; "all" stands for no filter.
  const [shown, setShown] = useUrlState<string>(`${kind}_status`, "active", [
    ...STATUSES,
    "all",
  ]);
  const status = shown === "all" ? "" : shown;
  const [page, setPage] = useUrlPage(`${kind}_page`);
  const [isAdding, setIsAdding] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<ResourceAccessEntry | null>(
    null,
  );

  const isGrant = kind === "grant";
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: [
      ...queryKeys.adminPermissions.resourceAccess(kind, resourceType, status),
      page,
    ],
    queryFn: () =>
      (isGrant ? listResourceGrants : listResourceDenies)({
        resource_type: resourceType || undefined,
        status: status || undefined,
        page,
      }),
  });
  const reload = () =>
    void queryClient.invalidateQueries({
      queryKey: isGrant
        ? queryKeys.adminPermissions.grants
        : queryKeys.adminPermissions.denies,
    });
  const revokeMutation = useMutation({
    mutationFn: isGrant ? revokeResourceGrant : revokeResourceDeny,
    onSuccess: () => {
      reload();
      setRevokeTarget(null);
    },
  });

  const columns = useMemo<TableColumn<ResourceAccessEntry>[]>(() => {
    const statusName = (value: string) =>
      value === "active" || value === "revoked" || value === "expired"
        ? t(`statuses.${value}`)
        : value;
    return [
      {
        id: "who",
        header: t("rules.who"),
        cell: (rule) => (
          <>
            <span className="block break-words">{ruleName(rule)}</span>
            <span className="text-app-ink-subtle block text-[13px] font-normal">
              {PRINCIPALS.has(rule.principal_type)
                ? t(`principals.${rule.principal_type}`)
                : rule.principal_type}
            </span>
          </>
        ),
      },
      {
        id: "action",
        header: t("columns.action"),
        cell: (rule) => actionName(rule.action),
      },
      {
        id: "resource",
        header: t("columns.resource"),
        cell: (rule) => (
          <>
            <span className="block">{resourceName(rule.resource_type)}</span>
            <span className="text-app-ink-subtle block text-[13px] break-all">
              {rule.resource_id ?? t("rules.allOfThem")}
            </span>
          </>
        ),
      },
      {
        id: "reason",
        header: t("columns.reason"),
        cell: (rule) => rule.reason ?? "-",
      },
      {
        id: "status",
        header: t("columns.status"),
        cell: (rule) => (
          <>
            <span className="block">{statusName(rule.status)}</span>
            {rule.status === "active" && rule.not_applied_reason ? (
              <span className="text-app-warning block text-[13px]">
                {t("rules.notApplied.label")}:{" "}
                {t(`rules.notApplied.${rule.not_applied_reason}`)}
              </span>
            ) : null}
            {rule.expires_at ? (
              <span className="text-app-ink-subtle block text-[13px]">
                {t("columns.expires")} <When value={rule.expires_at} />
              </span>
            ) : null}
          </>
        ),
      },
    ];
  }, [actionName, nameOf, resourceName, t]);

  const filtered =
    (apply: (value: string) => void) => (value: string | null) => {
      apply(value ?? "");
      setPage(1);
    };
  const add = canManage ? (
    <Button variant="primary" onClick={() => setIsAdding(true)}>
      {t(`rules.${kind}.add`)}
    </Button>
  ) : null;

  return (
    <div className="space-y-4">
      <p className="text-app-ink-muted max-w-2xl text-sm">
        {t(`rules.${kind}.description`)}
      </p>
      <AdminTable
        label={t(`rules.${kind}.title`)}
        columns={columns}
        rows={data?.items ?? []}
        rowId={ruleId}
        rowLabel={ruleName}
        rowActions={
          canManage
            ? (rule) =>
                rule.status === "active"
                  ? [
                      {
                        label: t("rules.remove"),
                        danger: true,
                        onSelect: () => {
                          revokeMutation.reset();
                          setRevokeTarget(rule);
                        },
                      },
                    ]
                  : []
            : undefined
        }
        filters={[
          {
            id: "status",
            label: t("columns.status"),
            value: status || null,
            initial: "active",
            onChange: filtered((value) => setShown(value || "all")),
            options: STATUSES.map((value) => ({
              value,
              label: t(`statuses.${value}`),
            })),
          },
          {
            id: "resource",
            label: t("columns.resource"),
            value: resourceType || null,
            onChange: filtered(setResourceType),
            options: RESOURCE_TYPES.map((value) => ({
              value,
              label: resourceName(value),
            })),
          },
        ]}
        toolbarActions={add}
        isLoading={isLoading}
        error={error}
        onRetry={() => void refetch()}
        emptyTitle={t(`rules.${kind}.empty`)}
        paging={
          data
            ? {
                kind: "pages",
                page: data.page,
                pageSize: data.page_size,
                total: data.total,
                onPageChange: setPage,
              }
            : undefined
        }
      />

      {isAdding ? (
        <AccessRuleDialog
          kind={kind}
          onClose={() => setIsAdding(false)}
          onSaved={() => {
            reload();
            setIsAdding(false);
          }}
        />
      ) : null}
      {revokeTarget ? (
        <ConfirmDialog
          open
          title={t(`rules.${kind}.removeTitle`)}
          description={t(`rules.${kind}.removeDescription`, {
            who: ruleName(revokeTarget),
            action: actionName(revokeTarget.action),
            resource: resourceName(revokeTarget.resource_type),
          })}
          confirmLabel={t("rules.remove")}
          pending={revokeMutation.isPending}
          error={
            revokeMutation.isError
              ? getApiErrorMessage(revokeMutation.error)
              : null
          }
          onConfirm={() => revokeMutation.mutate(revokeTarget.id)}
          onClose={() => setRevokeTarget(null)}
        />
      ) : null}
    </div>
  );
}
