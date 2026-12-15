"use client";

import { useTranslations } from "next-intl";

import { ProgressBar } from "@/components/admin/portability/ProgressBar";
import {
  formatByteCount,
  formatDateTime,
} from "@/components/admin/portability/download";
import { isActiveJob } from "@/components/admin/portability/useOrgJobs";
import type { OrgPortabilityJob } from "@/lib/schemas/org-portability";

const KNOWN_STAGES = new Set([
  "queued",
  "starting",
  "tables",
  "objects",
  "vectors",
  "graph",
  "finalize",
  "uploading",
  "completed",
  "failed",
  "cancelled",
]);

function numberOf(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function FullExportJobPanel({
  job,
  downloading,
  cancelling,
  onDownload,
  onCancel,
}: {
  job: OrgPortabilityJob;
  downloading: boolean;
  cancelling: boolean;
  onDownload: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("adminPortability.full");
  const active = isActiveJob(job);
  const stage = job.stage ?? job.status;
  const stageLabel = KNOWN_STAGES.has(stage) ? t(`stages.${stage}`) : stage;
  const tablesTotal = numberOf(job.progress?.tables_total);
  const tablesDone = numberOf(job.progress?.tables_done);
  const expired = job.status === "completed" && !job.download_available;

  return (
    <div className="rounded-lg border border-slate-200 p-4" aria-live="polite">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-slate-900">
            {t("job.title")}
          </p>
          <p className="text-xs text-slate-500">
            {t("job.created", { date: formatDateTime(job.created_at, "") })}
          </p>
        </div>
        <span className="rounded-full bg-slate-100 px-2 py-1 text-xs font-semibold text-slate-700">
          {t(`job.status.${job.status}`)}
        </span>
      </div>

      {active ? (
        <div className="mt-4 space-y-2">
          <p className="text-sm text-slate-700">
            {t("job.stage", { stage: stageLabel })}
          </p>
          <ProgressBar
            value={tablesDone}
            max={tablesTotal}
            label={t("job.progress")}
          />
          <p className="text-xs text-slate-500">
            {t("job.counters", {
              tables: `${tablesDone}/${tablesTotal}`,
              rows: numberOf(job.progress?.rows),
              objects: numberOf(job.progress?.objects),
              bytes: formatByteCount(numberOf(job.progress?.bytes)),
            })}
          </p>
          <button
            type="button"
            disabled={cancelling || job.cancel_requested_at !== null}
            onClick={onCancel}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:text-slate-400"
          >
            {job.cancel_requested_at !== null
              ? t("job.cancelling")
              : t("job.cancel")}
          </button>
        </div>
      ) : null}

      {job.status === "failed" && job.error_message ? (
        <p role="alert" className="mt-3 text-sm text-rose-700">
          {job.error_message}
        </p>
      ) : null}

      {job.download_available ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            disabled={downloading}
            onClick={onDownload}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:bg-indigo-300"
          >
            {downloading ? t("job.downloading") : t("job.download")}
          </button>
          <span className="text-xs text-slate-500">
            {t("job.expires", {
              date: formatDateTime(job.expires_at, t("job.unknown")),
            })}
          </span>
        </div>
      ) : null}

      {expired ? (
        <p className="mt-3 text-sm text-slate-600">{t("job.expired")}</p>
      ) : null}
    </div>
  );
}
