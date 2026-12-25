"use client";

import { Button } from "@/components/ui/Button";
import { useTranslations } from "next-intl";

import { jobFailureKey, stageKey } from "@/components/admin/portability/errors";
import { ProgressBar } from "@/components/admin/portability/ProgressBar";
import {
  formatByteCount,
  formatDateTime,
} from "@/components/admin/portability/download";
import { isActiveJob } from "@/components/admin/portability/useOrgJobs";
import type { StreamProgress } from "@/lib/api/request-stream";
import type { OrgPortabilityJob } from "@/lib/schemas/org-portability";

function numberOf(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function FullExportJobPanel({
  job,
  downloading,
  cancelling,
  progress,
  streamingSupported,
  onCancelDownload,
  onDownload,
  onCancel,
}: {
  job: OrgPortabilityJob;
  downloading: boolean;
  cancelling: boolean;
  progress: StreamProgress | null;
  streamingSupported: boolean;
  onCancelDownload: () => void;
  onDownload: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("adminPortability.full");
  const active = isActiveJob(job);
  const stage = job.stage ?? job.status;
  const known = stageKey(stage);
  const stageLabel = known ? t(`stages.${known}`) : t("stages.unknown");
  const tablesTotal = numberOf(job.progress?.tables_total);
  const tablesDone = numberOf(job.progress?.tables_done);
  const expired = job.status === "completed" && !job.download_available;

  return (
    <div className="border-app-border rounded-lg border p-4" aria-live="polite">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-app-ink text-sm font-semibold">{t("job.title")}</p>
          <p className="text-app-ink-subtle text-[13px]">
            {t("job.created", { date: formatDateTime(job.created_at, "") })}
          </p>
        </div>
        <span className="text-app-ink text-[13px] font-semibold">
          {t(`job.status.${job.status}`)}
        </span>
      </div>

      {active ? (
        <div className="mt-4 space-y-2">
          <p className="text-app-ink text-sm">
            {t("job.stage", { stage: stageLabel })}
          </p>
          <ProgressBar
            value={tablesDone}
            max={tablesTotal}
            label={t("job.progress")}
          />
          <p className="text-app-ink-subtle text-[13px]">
            {t("job.counters", {
              tables: `${tablesDone}/${tablesTotal}`,
              rows: numberOf(job.progress?.rows),
              objects: numberOf(job.progress?.objects),
              bytes: formatByteCount(numberOf(job.progress?.bytes)),
            })}
          </p>
          <Button
            disabled={cancelling || job.cancel_requested_at !== null}
            onClick={onCancel}
            size="sm"
          >
            {job.cancel_requested_at !== null
              ? t("job.cancelling")
              : t("job.cancel")}
          </Button>
        </div>
      ) : null}

      {job.status === "failed" ? (
        <p role="alert" className="text-app-danger mt-3 text-sm">
          {t(`errors.${jobFailureKey(job.error_message)}`)}
        </p>
      ) : null}

      {job.download_available ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button disabled={downloading} onClick={onDownload} variant="primary">
            {downloading ? t("job.downloading") : t("job.download")}
          </Button>
          {downloading ? (
            <Button onClick={onCancelDownload} size="sm">
              {t("job.cancelDownload")}
            </Button>
          ) : null}
          <span className="text-app-ink-subtle text-[13px]">
            {t("job.expires", {
              date: formatDateTime(job.expires_at, t("job.unknown")),
            })}
          </span>
        </div>
      ) : null}

      {downloading && progress ? (
        <div className="mt-3 space-y-1">
          {progress.total ? (
            <ProgressBar
              value={progress.received}
              max={progress.total}
              label={t("job.downloadProgress")}
            />
          ) : null}
          <p className="text-app-ink-subtle text-[13px]">
            {progress.total
              ? t("job.downloadedOf", {
                  received: formatByteCount(progress.received),
                  total: formatByteCount(progress.total),
                })
              : t("job.downloaded", {
                  received: formatByteCount(progress.received),
                })}
          </p>
        </div>
      ) : null}

      {job.download_available && !streamingSupported ? (
        <p className="text-app-ink-subtle mt-3 text-[13px]">
          {t("job.cliNote")}
        </p>
      ) : null}

      {expired ? (
        <p className="text-app-ink-muted mt-3 text-sm">{t("job.expired")}</p>
      ) : null}
    </div>
  );
}
