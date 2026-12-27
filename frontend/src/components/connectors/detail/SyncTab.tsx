"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import {
  formatDuration,
  isActiveRun,
  runTone,
} from "@/components/connectors/detail/connection-format";
import { RunProgress } from "@/components/connectors/detail/RunProgress";
import { StopSyncButton } from "@/components/connectors/detail/StopSyncButton";
import { SyncLog } from "@/components/connectors/detail/SyncLog";
import type { LogEntry } from "@/components/connectors/detail/use-sync-log";
import {
  FROM_LG,
  FROM_SM,
  PlainCell,
  PlainTable,
} from "@/components/documents/PlainTable";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import type { SyncRun } from "@/lib/api/connector-sync";

/** The running sync: what it does and how far it is. */
function CurrentSync({ run }: { run: SyncRun }) {
  const t = useTranslations("connectors.detail");
  const percent =
    run.items_seen > 0
      ? Math.min(Math.round((run.items_upserted / run.items_seen) * 100), 99)
      : null;
  const title = t("currentJob.inProgress", { trigger: run.trigger_type });
  return (
    <section aria-label={title} className="space-y-2 text-sm">
      <div className="flex flex-wrap justify-between gap-x-4">
        <p className="text-app-ink font-medium">{title}</p>
        <p className="text-app-ink-muted tabular-nums">
          {percent === null
            ? t(`statuses.${run.status}`)
            : t("currentJob.counts", {
                done: run.items_upserted,
                seen: run.items_seen,
              })}
        </p>
      </div>
      <div
        role="progressbar"
        aria-label={title}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent ?? undefined}
        className="bg-app-muted h-1.5 overflow-hidden rounded-full"
      >
        <div
          className="bg-app-accent h-full rounded-full transition-all"
          style={{ width: `${percent ?? 5}%` }}
        />
      </div>
      <div className="text-app-ink-muted">
        <RunProgress run={run} />
      </div>
      <StopSyncButton run={run} />
    </section>
  );
}

function RunRow({
  run,
  canStop,
  canRetry,
  isRetrying,
  onRetry,
}: {
  run: SyncRun;
  /** Another sync that runs besides the one shown on top. */
  canStop: boolean;
  canRetry: boolean;
  isRetrying: boolean;
  onRetry: (runId: string) => void;
}) {
  const t = useTranslations("connectors.detail");
  const counts = t("table.itemCounts", {
    seen: run.items_seen,
    upserted: run.items_upserted,
    deleted: run.items_deleted,
  });
  return (
    <tr>
      <PlainCell>
        <StatusText
          label={
            t.has(`statuses.${run.status}`)
              ? t(`statuses.${run.status}`)
              : run.status
          }
          tone={runTone(run.status)}
        />
        <div className="mt-0.5 max-w-md text-xs">
          <RunProgress run={run} />
        </div>
        <p className="mt-0.5 text-xs lg:hidden">{counts}</p>
      </PlainCell>
      <PlainCell className={FROM_SM}>
        {t(`triggers.${run.trigger_type}`)}
      </PlainCell>
      <PlainCell className={FROM_LG}>{counts}</PlainCell>
      <PlainCell className={`${FROM_SM} tabular-nums`}>
        {formatDuration(run)}
      </PlainCell>
      <PlainCell>
        {run.started_at ? <RelativeDate value={run.started_at} /> : "-"}
      </PlainCell>
      <PlainCell className="text-end">
        {canStop ? <StopSyncButton run={run} /> : null}
        {canRetry ? (
          <Button
            size="sm"
            disabled={isRetrying}
            onClick={() => onRetry(run.id)}
          >
            {t("actions.retry")}
          </Button>
        ) : null}
      </PlainCell>
    </tr>
  );
}

/** The running sync, its live log, the schedules and the last runs. */
export function SyncTab({
  runs,
  activeRun,
  schedules,
  removedJobIds,
  isLoading,
  error,
  onReload,
  isRetrying,
  onRetry,
  log,
}: {
  runs: SyncRun[];
  activeRun: SyncRun | undefined;
  schedules: ReactNode;
  /** The server does not repeat runs of a removed schedule. */
  removedJobIds: ReadonlySet<string>;
  isLoading: boolean;
  error: unknown;
  onReload: () => void;
  isRetrying: boolean;
  onRetry: (runId: string) => void;
  log: LogEntry[];
}) {
  const t = useTranslations("connectors.detail");
  return (
    <div className="space-y-8">
      {activeRun ? <CurrentSync run={activeRun} /> : null}
      <SyncLog entries={log} isActive={Boolean(activeRun)} />
      {schedules}
      <section aria-labelledby="sync-runs-title">
        <h2
          id="sync-runs-title"
          className="text-app-ink mb-3 text-base font-semibold"
        >
          {t("runs.title")}
        </h2>
        <SectionState
          isLoading={isLoading}
          error={error}
          onRetry={onReload}
          isEmpty={runs.length === 0}
          emptyTitle={t("runs.emptyTitle")}
          emptyDescription={t("runs.emptyDescription")}
        >
          <PlainTable
            label={t("runs.title")}
            columns={[
              { label: t("table.status") },
              { label: t("table.trigger"), className: FROM_SM },
              { label: t("table.items"), className: FROM_LG },
              { label: t("table.duration"), className: FROM_SM },
              { label: t("table.started") },
              { label: t("table.actions"), srOnly: true },
            ]}
          >
            {runs.map((run) => (
              <RunRow
                key={run.id}
                run={run}
                canStop={isActiveRun(run) && run.id !== activeRun?.id}
                canRetry={
                  run.status === "failed" && !removedJobIds.has(run.sync_job_id)
                }
                isRetrying={isRetrying}
                onRetry={onRetry}
              />
            ))}
          </PlainTable>
        </SectionState>
      </section>
    </div>
  );
}
