"use client";

import { Button } from "@/components/ui/Button";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatInteger } from "@/lib/dashboard";
import { useAuditLogsController } from "@/components/admin/audit-logs/useAuditLogsController";

export function AuditSummary({
  ctl,
}: {
  ctl: ReturnType<typeof useAuditLogsController>;
}) {
  const {
    t,
    exportsEnabled,
    exportMutation,
    pageTotal,
    uniqueActors,
    securityAlerts,
  } = ctl;

  return (
    <>
      <header className="border-app-border bg-app-surface rounded-lg border p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-app-accent mb-1 text-[13px] font-semibold">
              {t("eyebrow")}
            </p>
            <h1 className="text-app-ink text-3xl font-semibold">
              {t("title")}
            </h1>
            <p className="text-app-ink mt-2 max-w-3xl text-sm">
              {t("description")}
            </p>
          </div>

          <div className="flex flex-wrap items-end gap-2">
            {exportsEnabled ? (
              <>
                <Button
                  onClick={() => exportMutation.mutate("csv")}
                  disabled={exportMutation.isPending}
                >
                  {exportMutation.isPending
                    ? t("preparingExport")
                    : t("exportCsv")}
                </Button>
                <Button
                  onClick={() => exportMutation.mutate("json")}
                  disabled={exportMutation.isPending}
                >
                  {t("exportJson")}
                </Button>
              </>
            ) : null}
          </div>
        </div>

        {exportMutation.isError ? (
          <p className="text-app-danger mt-3 text-sm">
            {getApiErrorMessage(exportMutation.error)}
          </p>
        ) : null}
      </header>

      <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <article className="border-app-border bg-app-surface rounded-lg border p-5">
          <p className="text-app-ink-muted text-[13px] font-semibold">
            {t("totalEvents")}
          </p>
          <p className="text-app-ink mt-2 font-mono text-3xl font-semibold">
            {formatInteger(pageTotal)}
          </p>
        </article>

        <article className="border-app-danger bg-app-danger-soft rounded-lg border p-5">
          <p className="text-app-danger text-[13px] font-semibold">
            {t("securityAlerts")}
          </p>
          <p className="text-app-danger mt-2 font-mono text-3xl font-semibold">
            {formatInteger(securityAlerts)}
          </p>
        </article>

        <article className="border-app-border bg-app-surface rounded-lg border p-5">
          <p className="text-app-ink-muted text-[13px] font-semibold">
            {t("uniqueActors")}
          </p>
          <p className="text-app-ink mt-2 font-mono text-3xl font-semibold">
            {formatInteger(uniqueActors)}
          </p>
        </article>

        <article className="border-app-success bg-app-success-soft rounded-lg border p-5">
          <p className="text-app-success text-[13px] font-semibold">
            {t("exportStatus")}
          </p>
          <p className="text-app-success mt-2 text-lg font-semibold">
            {exportsEnabled ? t("ready") : t("disabled")}
          </p>
        </article>
      </section>
    </>
  );
}
