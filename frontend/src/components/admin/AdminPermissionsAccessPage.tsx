"use client";

import { useDeferredValue, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";

import { AccessNumbers } from "@/components/admin/access/AccessNumbers";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { CONFLICT_STATUSES } from "@/components/admin/permissions/conflictWords";
import {
  CHECK_ACTIONS,
  RESOURCE_TYPES,
  useAccessWords,
} from "@/components/admin/permissions/permissionsShared";
import { roleKey } from "@/components/admin/team/teamShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn, TableFilter } from "@/components/ui/table/types";
import {
  useUrlFilters,
  useUrlPage,
  useUrlState,
} from "@/components/ui/use-url-state";
import { updateConflictStatus } from "@/lib/api/conflicts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { revokeResourceGrant } from "@/lib/api/permissions";
import {
  exportPermissionsAccessReport,
  listPermissionsAccessRows,
} from "@/lib/api/permissions-access";
import { queryKeys } from "@/lib/api/query";
import type {
  PermissionsAccessQuery,
  PermissionsAccessRow,
} from "@/lib/schemas/permissions-access";
import { usePermissions } from "@/lib/use-permissions";

const PAGE_SIZE = 25;
const ROLES = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "security_admin",
  "billing_admin",
  "developer",
] as const;
const SOURCES = [
  "explicit_grant",
  "explicit_deny",
  "connector_acl",
  "conflict",
] as const;

const FILTERS = {
  role: ROLES,
  access_source: SOURCES,
  resource_type: RESOURCE_TYPES,
  conflict_status: CONFLICT_STATUSES,
};
type FilterKey = keyof typeof FILTERS;
const rowId = (row: PermissionsAccessRow) => row.id;

/** Address of the checker, filled with the person and resource of a row. */
function checkHref(row: PermissionsAccessRow, userId: string): string {
  const query = new URLSearchParams({
    tab: "check",
    user: userId,
    resource_type: row.resource_type,
    // "read_only", "denied" and "conflict" are not actions the checker knows.
    action: CHECK_ACTIONS.includes(row.access_level)
      ? row.access_level
      : "view",
  });
  if (row.resource_id) query.set("resource", row.resource_id);
  return `/admin/people/access?${query.toString()}`;
}

export function AdminPermissionsAccessPage() {
  const t = useTranslations("adminPermissionsAccess");
  const { hasPermission } = usePermissions();
  if (!hasPermission("security_center:view")) {
    return (
      <ForbiddenState
        title={t("access.restrictedTitle")}
        description={t("access.restrictedDescription")}
        backHref="/admin"
      />
    );
  }
  return (
    <AccessReport canExport={hasPermission("security_center:configure")} />
  );
}

function AccessReport({ canExport }: { canExport: boolean }) {
  const t = useTranslations("adminPermissionsAccess");
  const tTeam = useTranslations("adminTeam");
  const { resourceName, actionName } = useAccessWords();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [filters, setFilters] = useUrlFilters(FILTERS, "report_");
  const [search, setSearch] = useUrlState("report_q", "");
  const [page, setPage] = useUrlPage("report_page");
  const [removeTarget, setRemoveTarget] = useState<PermissionsAccessRow | null>(
    null,
  );

  const term = useDeferredValue(search.trim());
  const query: PermissionsAccessQuery = {
    ...filters,
    ...(term ? { search: term } : {}),
  };
  const pageQuery = { ...query, page, page_size: PAGE_SIZE };
  const rowsQuery = useQuery({
    queryKey: queryKeys.admin.permissionsAccessRows(pageQuery),
    queryFn: () => listPermissionsAccessRows(pageQuery),
  });
  const refresh = () =>
    queryClient.invalidateQueries({
      queryKey: ["admin", "permissions-access"],
    });

  const removeMutation = useMutation({
    mutationFn: revokeResourceGrant,
    onSuccess: () => {
      setRemoveTarget(null);
      return refresh();
    },
  });
  const conflictMutation = useMutation({
    mutationFn: (conflictId: string) =>
      updateConflictStatus(conflictId, { status: "investigating" }),
    onSuccess: refresh,
  });
  const exportMutation = useMutation({
    mutationFn: async () => {
      const url = URL.createObjectURL(
        await exportPermissionsAccessReport(query),
      );
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "permissions-access-report.csv";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    },
  });

  const personName = (row: PermissionsAccessRow) =>
    row.user_name ?? row.user_email ?? t("table.unknownUser");
  const columns = useMemo<TableColumn<PermissionsAccessRow>[]>(
    () => [
      {
        id: "user",
        header: t("table.user"),
        cell: (row) => (
          <>
            <span className="block">
              {row.user_name ?? t("table.unknownUser")}
            </span>
            <span className="text-app-ink-subtle block text-[13px] font-normal break-all">
              {[row.user_email, row.role].filter(Boolean).join(" · ")}
            </span>
          </>
        ),
      },
      {
        id: "access",
        header: t("table.accessLevel"),
        cell: (row) => actionName(row.access_level),
      },
      {
        id: "resource",
        header: t("table.resource"),
        cell: (row) => (
          <>
            <span className="block break-words">
              {row.resource_label ?? row.resource_id ?? "-"}
            </span>
            <span className="text-app-ink-subtle block text-[13px]">
              {resourceName(row.resource_type)}
            </span>
          </>
        ),
      },
      {
        id: "source",
        header: t("table.accessSource"),
        cell: (row) => (
          <>
            <span className="block">
              {t(`accessSource.${row.access_source}`)}
            </span>
            {row.conflict_status ? (
              <StateText
                tone="warning"
                label={t(`conflictStatus.${row.conflict_status}`)}
              />
            ) : null}
          </>
        ),
      },
      {
        id: "team",
        header: t("table.team"),
        cell: (row) => row.team ?? "-",
        defaultHidden: true,
      },
      {
        id: "last",
        header: t("table.lastAccess"),
        cell: (row) => <When value={row.last_access} />,
      },
    ],
    [actionName, resourceName, t],
  );

  function rowActions(row: PermissionsAccessRow): MenuAction[] {
    const { user_id: userId, grant_id: grantId, conflict_id: conflictId } = row;
    const actions: MenuAction[] = [];
    if (userId) {
      actions.push({
        label: t("actions.openDebugger"),
        onSelect: () => router.push(checkHref(row, userId)),
      });
    }
    if (userId || row.resource_id) {
      actions.push({
        label: t("actions.reviewRules"),
        onSelect: () => router.push("/admin/people/roles?tab=access"),
      });
    }
    if (conflictId) {
      actions.push({
        label: t("actions.fixConflict"),
        disabled: conflictMutation.isPending,
        onSelect: () => conflictMutation.mutate(conflictId),
      });
    }
    if (grantId) {
      actions.push({
        label: t("actions.removeBroadAccess"),
        danger: true,
        onSelect: () => {
          removeMutation.reset();
          setRemoveTarget(row);
        },
      });
    }
    return actions;
  }

  const filter = (
    key: FilterKey,
    label: string,
    options: TableFilter["options"],
  ): TableFilter => ({
    id: key,
    label,
    options,
    value: filters[key] ?? null,
    onChange: (value) => {
      setFilters({ [key]: value });
      setPage(1);
    },
  });
  const failed = exportMutation.error ?? conflictMutation.error;

  return (
    <TabPage
      description={t("header.description")}
      actions={
        <>
          <Button
            onClick={() => void refresh()}
            loading={rowsQuery.isFetching && !rowsQuery.isLoading}
          >
            {t("actions.refresh")}
          </Button>
          {canExport ? (
            <Button
              variant="primary"
              onClick={() => exportMutation.mutate()}
              loading={exportMutation.isPending}
            >
              {t("actions.export")}
            </Button>
          ) : null}
        </>
      }
    >
      {failed ? (
        <Notice tone="danger">{getApiErrorMessage(failed)}</Notice>
      ) : null}
      <AccessNumbers />
      <AdminTable
        label={t("header.title")}
        columns={columns}
        rows={rowsQuery.data?.items ?? []}
        rowId={rowId}
        rowLabel={personName}
        rowActions={rowActions}
        search={{
          value: search,
          onChange: (value) => {
            setSearch(value);
            setPage(1);
          },
          placeholder: t("filters.searchPlaceholder"),
        }}
        filters={[
          filter(
            "role",
            t("filters.role"),
            ROLES.map((value) => ({ value, label: tTeam(roleKey(value)) })),
          ),
          filter(
            "access_source",
            t("filters.accessSource"),
            SOURCES.map((value) => ({
              value,
              label: t(`accessSource.${value}`),
            })),
          ),
        ]}
        moreFilters={[
          filter(
            "resource_type",
            t("filters.resourceType"),
            RESOURCE_TYPES.map((value) => ({
              value,
              label: resourceName(value),
            })),
          ),
          filter(
            "conflict_status",
            t("filters.conflictStatus"),
            CONFLICT_STATUSES.map((value) => ({
              value,
              label: t(`conflictStatus.${value}`),
            })),
          ),
        ]}
        isLoading={rowsQuery.isLoading}
        error={rowsQuery.error}
        onRetry={() => void rowsQuery.refetch()}
        emptyTitle={t("states.empty")}
        paging={
          rowsQuery.data && rowsQuery.data.total > 0
            ? {
                kind: "pages",
                page,
                pageSize: PAGE_SIZE,
                total: rowsQuery.data.total,
                onPageChange: setPage,
              }
            : undefined
        }
      />
      {removeTarget?.grant_id ? (
        <ConfirmDialog
          open
          title={t("removeDialog.title")}
          description={t("removeDialog.description", {
            person: personName(removeTarget),
            resource:
              removeTarget.resource_label ??
              resourceName(removeTarget.resource_type),
          })}
          confirmLabel={t("actions.removeBroadAccess")}
          pending={removeMutation.isPending}
          error={
            removeMutation.isError
              ? getApiErrorMessage(removeMutation.error)
              : null
          }
          onConfirm={() => removeMutation.mutate(removeTarget.grant_id!)}
          onClose={() => setRemoveTarget(null)}
        />
      ) : null}
    </TabPage>
  );
}
