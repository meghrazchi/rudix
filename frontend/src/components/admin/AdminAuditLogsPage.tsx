"use client";

import { useDeferredValue, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AuditEventDrawer } from "@/components/admin/audit-logs/AuditEventDrawer";
import {
  AUDIT_PAGE_LIMIT,
  buildExportFilename,
  eventName,
  getActorLabel,
  triggerBlobDownload,
} from "@/components/admin/audit-logs/auditShared";
import {
  DetailFilters,
  type DetailFilterValues,
} from "@/components/admin/audit-logs/DetailFilters";
import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import {
  exportAuditLogs,
  listAuditLogs,
  type AuditLogExportFormat,
  type AuditLogListItemResponse,
  type AuditLogListQuery,
} from "@/lib/api/admin-usage";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  canViewAdminUsage,
  resolveUsageDateRange,
  type DashboardRangePreset,
} from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";
import { useAuthSession } from "@/lib/use-auth-session";

const RANGES = ["7d", "30d", "90d"] as const;
const RESULTS = ["success", "failure", "unknown"] as const;
const DEFAULT_RANGE: DashboardRangePreset = "30d";
type Row = AuditLogListItemResponse;

const labelOf = (row: Row) => eventName(row.action);

export function AdminAuditLogsPage() {
  const t = useTranslations("adminAuditLogs");
  const session = useAuthSession().state.session;
  if (!canViewAdminUsage(session?.role)) {
    return (
      <ForbiddenState
        title={t("restricted")}
        description={t("restrictedDescription")}
      />
    );
  }
  return <AuditLog organizationId={session?.organizationId ?? undefined} />;
}

function AuditLog({ organizationId }: { organizationId: string | undefined }) {
  const t = useTranslations("adminAuditLogs");
  const exportsEnabled = getFrontendRuntimeConfig().features.exports;
  const [range, setRange] = useState<DashboardRangePreset>(DEFAULT_RANGE);
  const [result, setResult] = useState<string | null>(null);
  const [details, setDetails] = useState<DetailFilterValues>({});
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [isFiltering, setIsFiltering] = useState(false);
  const [selected, setSelected] = useState<Row | null>(null);

  const dates = useMemo(() => resolveUsageDateRange(range), [range]);
  const term = useDeferredValue(search.trim());
  const filters: AuditLogListQuery = {
    from: dates.from,
    to: dates.to,
    organization_id: organizationId,
    ...details,
    result: (result ?? "all") as AuditLogListQuery["result"],
    ...(term ? { search: term } : {}),
  };
  const query = {
    ...filters,
    limit: AUDIT_PAGE_LIMIT,
    offset: (page - 1) * AUDIT_PAGE_LIMIT,
  };
  const auditQuery = useQuery({
    queryKey: queryKeys.admin.auditLogs(query),
    queryFn: () => listAuditLogs(query),
  });
  const exportMutation = useMutation({
    mutationFn: (format: AuditLogExportFormat) =>
      exportAuditLogs(format, filters),
    onSuccess: (blob, format) =>
      triggerBlobDownload(
        blob,
        buildExportFilename(format, dates.from, dates.to),
      ),
  });

  const columns = useMemo<TableColumn<Row>[]>(
    () => [
      {
        id: "event",
        header: t("event"),
        cell: labelOf,
      },
      {
        id: "actor",
        header: t("actor"),
        cell: (row) => (
          <span className="break-all">{getActorLabel(row, t("system"))}</span>
        ),
      },
      {
        id: "result",
        header: t("result"),
        cell: (row) => (
          <StateText
            tone={row.result === "failure" ? "danger" : "neutral"}
            label={t(row.result ?? "unknown")}
          />
        ),
      },
      {
        id: "severity",
        header: t("severity"),
        cell: (row) => row.severity ?? "-",
        defaultHidden: true,
      },
      {
        id: "ip",
        header: t("ipAddress"),
        cell: (row) => row.ip_address ?? "-",
        defaultHidden: true,
      },
      {
        id: "time",
        header: t("time"),
        cell: (row) => <When value={row.created_at} />,
      },
    ],
    [t],
  );

  if (isForbiddenError(auditQuery.error)) {
    return (
      <ForbiddenState
        title={t("unavailable")}
        description={t("unavailableDescription")}
        requestId={extractRequestIdFromError(auditQuery.error)}
      />
    );
  }

  if (isApiClientError(auditQuery.error) && auditQuery.error.status === 404) {
    return (
      <AdminPage page="auditLog">
        <p className="text-app-ink-muted text-sm">{t("endpointUnavailable")}</p>
      </AdminPage>
    );
  }

  /** Every new filter starts at the first page. */
  const fromStart =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      set(value);
      setPage(1);
    };
  const detailCount = Object.keys(details).length;
  return (
    <AdminPage
      page="auditLog"
      actions={
        exportsEnabled
          ? (["csv", "json"] as const).map((format) => (
              <Button
                key={format}
                onClick={() => exportMutation.mutate(format)}
                disabled={exportMutation.isPending}
                loading={
                  exportMutation.isPending &&
                  exportMutation.variables === format
                }
              >
                {t(format === "csv" ? "exportCsv" : "exportJson")}
              </Button>
            ))
          : null
      }
    >
      <div className="space-y-4">
        {exportMutation.isError ? (
          <Notice tone="danger" onDismiss={() => exportMutation.reset()}>
            {getApiErrorMessage(exportMutation.error)}
          </Notice>
        ) : null}
        <AdminTable
          label={t("title")}
          columns={columns}
          rows={auditQuery.data?.items ?? []}
          rowId={(row) => row.audit_log_id}
          rowLabel={labelOf}
          onRowOpen={setSelected}
          isLoading={auditQuery.isLoading}
          error={auditQuery.error}
          onRetry={() => void auditQuery.refetch()}
          emptyTitle={t("empty")}
          search={{
            value: search,
            onChange: fromStart(setSearch),
            placeholder: t("searchPlaceholder"),
          }}
          filters={[
            {
              id: "range",
              label: t("dateRange"),
              options: RANGES.map((value) => ({
                value,
                label: t(`ranges.${value}`),
              })),
              value: range,
              onChange: fromStart((value) =>
                setRange((value as DashboardRangePreset) ?? DEFAULT_RANGE),
              ),
            },
            {
              id: "result",
              label: t("result"),
              options: RESULTS.map((value) => ({ value, label: t(value) })),
              value: result,
              onChange: fromStart(setResult),
            },
          ]}
          toolbarActions={
            <>
              {detailCount > 0 ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => fromStart(setDetails)({})}
                >
                  {t("clearFilters")}
                </Button>
              ) : null}
              <Button size="sm" onClick={() => setIsFiltering(true)}>
                {detailCount > 0
                  ? t("moreFiltersCount", { count: detailCount })
                  : t("moreFilters")}
              </Button>
            </>
          }
          paging={{
            kind: "pages",
            page,
            pageSize: AUDIT_PAGE_LIMIT,
            total: auditQuery.data?.total ?? 0,
            onPageChange: setPage,
          }}
        />
      </div>
      {isFiltering ? (
        <DetailFilters
          values={details}
          onApply={(values) => {
            fromStart(setDetails)(values);
            setIsFiltering(false);
          }}
          onClose={() => setIsFiltering(false)}
        />
      ) : null}
      {selected ? (
        <AuditEventDrawer event={selected} onClose={() => setSelected(null)} />
      ) : null}
    </AdminPage>
  );
}
