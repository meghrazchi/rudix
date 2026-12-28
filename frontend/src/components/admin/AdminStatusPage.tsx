"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { IncidentDrawer } from "@/components/admin/incidents/IncidentDrawer";
import { ReportDialog } from "@/components/admin/incidents/ReportDialog";
import {
  INCIDENT_SEVERITIES,
  INCIDENT_STATUSES,
} from "@/components/admin/incidents/incident-values";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter, useUrlPage } from "@/components/ui/use-url-state";
import {
  getStatusSnapshot,
  listIncidents,
  type IncidentSeverity,
  type IncidentStatus,
  type IncidentSummary,
  type IncidentsQuery,
} from "@/lib/api/incidents";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 25;
/** Everything that is not solved yet, whatever its status. */
const OPEN = "open";

/** Disruptions: report, follow and close them. */
export function AdminStatusPage() {
  const t = useTranslations("adminStatus");
  const nav = useTranslations("nav.items.incidents");
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  const [status, setStatus] = useUrlFilter<string>("status", [
    OPEN,
    ...INCIDENT_STATUSES,
  ]);
  const [severity, setSeverity] = useUrlFilter<string>(
    "severity",
    INCIDENT_SEVERITIES,
  );
  const [page, setPage] = useUrlPage();
  const [opened, setOpened] = useState<IncidentSummary | null>(null);
  const [reporting, setReporting] = useState(false);
  const query: IncidentsQuery = {
    page,
    page_size: PAGE_SIZE,
    active_only: status === OPEN || undefined,
    status: status && status !== OPEN ? (status as IncidentStatus) : undefined,
    severity: (severity as IncidentSeverity | null) ?? undefined,
  };
  const list = useQuery({
    queryKey: queryKeys.admin.incidents(query),
    queryFn: () => listIncidents(query),
    enabled: allowed,
  });
  if (!allowed || isForbiddenError(list.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("access.restrictedTitle")}
          description={t("access.restrictedDescription")}
          requestId={extractRequestIdFromError(list.error)}
        />
      </PageContainer>
    );
  }
  const columns: TableColumn<IncidentSummary>[] = [
    {
      id: "title",
      header: t("fields.title"),
      cell: (row) => <span dir="auto">{row.title}</span>,
    },
    {
      id: "status",
      header: t("fields.status"),
      cell: (row) => t(`statuses.${row.status}`),
    },
    {
      id: "severity",
      hideOnPhone: true,
      header: t("fields.severity"),
      cell: (row) => (
        <span
          className={
            row.severity === "critical" && row.status !== "resolved"
              ? "text-app-danger"
              : undefined
          }
        >
          {t(`severities.${row.severity}`)}
        </span>
      ),
    },
    {
      id: "services",
      hideOnPhone: true,
      header: t("table.affected"),
      cell: (row) => row.affected_services.join(", ") || "-",
    },
    {
      id: "public",
      hideOnPhone: true,
      header: t("table.shownTo"),
      cell: (row) => t(row.is_public ? "table.everyone" : "table.admins"),
    },
    {
      id: "started",
      hideOnPhone: true,
      header: t("fields.started"),
      cell: (row) => <RelativeDate value={row.started_at} />,
    },
  ];

  return (
    <ListTemplate
      title={nav("label")}
      description={nav("description")}
      summary={<Now />}
      actions={
        <Button variant="primary" onClick={() => setReporting(true)}>
          {t("create.title")}
        </Button>
      }
      overlay={
        <>
          {opened ? (
            <IncidentDrawer incident={opened} onClose={() => setOpened(null)} />
          ) : null}
          {reporting ? (
            <ReportDialog onClose={() => setReporting(false)} />
          ) : null}
        </>
      }
    >
      <DataTable
        label={nav("label")}
        columns={columns}
        rows={list.data?.items ?? []}
        rowId={(row) => row.id}
        onRowOpen={setOpened}
        storageKey="incidents"
        filters={[
          {
            id: "status",
            label: t("fields.status"),
            value: status,
            onChange: (value) => {
              setStatus(value);
              setPage(1);
            },
            options: [
              { value: OPEN, label: t("filters.activeOnly") },
              ...INCIDENT_STATUSES.map((value) => ({
                value,
                label: t(`statuses.${value}`),
              })),
            ],
          },
          {
            id: "severity",
            label: t("fields.severity"),
            value: severity,
            onChange: (value) => {
              setSeverity(value);
              setPage(1);
            },
            options: INCIDENT_SEVERITIES.map((value) => ({
              value,
              label: t(`severities.${value}`),
            })),
          },
        ]}
        isLoading={list.isPending}
        error={list.error}
        onRetry={() => void list.refetch()}
        emptyTitle={t("states.empty")}
        emptyDescription={t("states.emptyHint")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: list.data?.total ?? 0,
          onPageChange: setPage,
        }}
      />
    </ListTemplate>
  );
}

/** The state right now in one sentence, checked every minute. */
function Now() {
  const t = useTranslations("adminStatus.now");
  // The snapshot also counts failed jobs, which have no event.
  const refetchInterval = useRealtimeAwareInterval(60_000, { covered: false });
  const snapshot = useQuery({
    queryKey: queryKeys.admin.statusSnapshot,
    queryFn: getStatusSnapshot,
    refetchInterval,
    refetchIntervalInBackground: false,
  });
  if (!snapshot.data) return null;
  const {
    active_incidents: active,
    recently_resolved: solved,
    open_failed_job_count: jobs,
  } = snapshot.data;
  return (
    <p className="text-app-ink text-base">
      <span className={active.length > 0 ? "text-app-danger" : undefined}>
        {t("active", { count: active.length })}
      </span>{" "}
      {solved.length > 0 ? `${t("solved", { count: solved.length })} ` : null}
      {jobs > 0 ? (
        <Link
          href="/admin/sources/processing?tab=failed"
          className="app-focus text-app-accent rounded font-medium hover:underline"
        >
          {t("failedJobs", { count: jobs })}
        </Link>
      ) : null}
    </p>
  );
}
