"use client";

import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatInteger } from "@/lib/dashboard";
import {
  AUDIT_PAGE_LIMIT,
  formatTimestamp,
  resultPillClass,
  getActorLabel,
} from "@/components/admin/audit-logs/auditShared";
import { useAuditLogsController } from "@/components/admin/audit-logs/useAuditLogsController";

export function AuditResultsTable({
  ctl,
}: {
  ctl: ReturnType<typeof useAuditLogsController>;
}) {
  const {
    t,
    setOffset,
    selectedEvent,
    auditQuery,
    endpointUnavailable,
    rows,
    pageTotal,
    pageStart,
    pageEnd,
    hasPreviousPage,
    hasNextPage,
    openEventDetails,
  } = ctl;

  return (
    <section className="border-app-border bg-app-surface overflow-hidden rounded-lg border">
      <div className="border-app-border bg-app-subtle flex flex-wrap items-start justify-between gap-3 border-b px-4 py-3">
        <h2 className="text-app-ink text-lg font-semibold">
          {t("auditEvents")}
        </h2>
        {auditQuery.isSuccess ? (
          <p className="text-app-ink-muted text-[13px] font-semibold">
            {t("showingCompact", {
              start: formatInteger(pageStart),
              end: formatInteger(pageEnd),
              total: formatInteger(pageTotal),
            })}
          </p>
        ) : null}
      </div>

      {endpointUnavailable ? (
        <EmptyState
          compact
          className="border-app-border bg-app-surface m-4 rounded-lg border border-dashed px-3 py-3"
          title={t("endpointUnavailable")}
          description={t("endpointUnavailableDescription")}
        />
      ) : null}
      {auditQuery.isLoading ? (
        <LoadingState
          compact
          className="border-app-border bg-app-surface text-app-ink-muted m-4 rounded-lg border px-3 py-2 text-sm"
          title={t("loading")}
        />
      ) : null}
      {auditQuery.isError && !endpointUnavailable ? (
        <div className="m-4">
          <ErrorState
            compact
            error={auditQuery.error}
            description={getApiErrorMessage(auditQuery.error)}
            onRetry={() => {
              void auditQuery.refetch();
            }}
          />
        </div>
      ) : null}
      {auditQuery.isSuccess && rows.length === 0 ? (
        <EmptyState
          compact
          className="border-app-border bg-app-surface text-app-ink-muted m-4 rounded-lg border px-3 py-2 text-sm"
          title={t("empty")}
        />
      ) : null}

      {auditQuery.isSuccess && rows.length > 0 ? (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full border-collapse text-sm">
              <thead className="border-app-border bg-app-surface border-b">
                <tr className="text-app-ink-muted text-start text-[13px] font-semibold">
                  <th className="px-4 py-3">{t("timestampUtc")}</th>
                  <th className="px-4 py-3">{t("actor")}</th>
                  <th className="px-4 py-3">{t("action")}</th>
                  <th className="px-4 py-3">{t("entity")}</th>
                  <th className="px-4 py-3 text-center">{t("result")}</th>
                  <th className="px-4 py-3">{t("ipAddress")}</th>
                  <th className="px-4 py-3">{t("details")}</th>
                </tr>
              </thead>
              <tbody className="divide-app-border divide-y">
                {rows.map((item) => {
                  const isSelected =
                    selectedEvent?.audit_log_id === item.audit_log_id;

                  return (
                    <tr
                      key={item.audit_log_id}
                      onClick={(event) =>
                        openEventDetails(item, event.currentTarget)
                      }
                      className={`cursor-pointer transition-colors ${
                        isSelected ? "bg-app-subtle" : "hover:bg-app-subtle"
                      }`}
                    >
                      <td className="text-app-ink px-4 py-3 font-mono text-[13px]">
                        {formatTimestamp(item.created_at)}
                      </td>
                      <td className="text-app-ink px-4 py-3 text-sm font-medium">
                        {getActorLabel(item, t("system"))}
                      </td>
                      <td className="px-4 py-3">
                        <span className="border-app-border bg-app-subtle text-app-accent rounded border px-2 py-1 font-mono text-[13px]">
                          {item.action}
                        </span>
                      </td>
                      <td className="text-app-ink px-4 py-3 text-sm">
                        {item.resource_type}
                        {item.resource_id ? `:${item.resource_id}` : ""}
                      </td>
                      <td className="px-4 py-3 text-center">
                        <span
                          className={`rounded-full px-2 py-1 text-[10px] font-semibold tracking-wide uppercase ${resultPillClass(
                            item.result,
                          )}`}
                        >
                          {t(item.result ?? "unknown")}
                        </span>
                      </td>
                      <td className="text-app-ink px-4 py-3 font-mono text-[13px]">
                        {item.ip_address ?? "-"}
                      </td>
                      <td className="px-4 py-3">
                        <Button
                          onClick={(event) => {
                            event.stopPropagation();
                            openEventDetails(item, event.currentTarget);
                          }}
                          size="sm"
                        >
                          {t("viewDetails")}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="border-app-border flex items-center justify-between gap-3 border-t px-4 py-3">
            <p className="text-app-ink text-sm">
              {t("showingEvents", {
                start: formatInteger(pageStart),
                end: formatInteger(pageEnd),
                total: formatInteger(pageTotal),
              })}
            </p>
            <div className="flex items-center gap-2">
              <Button
                onClick={() =>
                  setOffset((previous) =>
                    Math.max(0, previous - AUDIT_PAGE_LIMIT),
                  )
                }
                disabled={!hasPreviousPage || auditQuery.isFetching}
              >
                {t("previous")}
              </Button>
              <Button
                onClick={() =>
                  setOffset((previous) => previous + AUDIT_PAGE_LIMIT)
                }
                disabled={!hasNextPage || auditQuery.isFetching}
              >
                {t("next")}
              </Button>
            </div>
          </div>
        </>
      ) : null}
    </section>
  );
}
