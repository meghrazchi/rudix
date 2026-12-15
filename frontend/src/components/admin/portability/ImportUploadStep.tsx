"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ProgressBar } from "@/components/admin/portability/ProgressBar";
import { PortabilityErrorAlert } from "@/components/admin/portability/errors";
import { formatByteCount } from "@/components/admin/portability/download";
import {
  uploadImportArchive,
  type UploadProgress,
} from "@/lib/api/org-import-upload";
import type { ImportUploadStatus } from "@/lib/schemas/org-portability";

export function ImportUploadStep({
  resume,
  onUploaded,
}: {
  resume: ImportUploadStatus | null;
  onUploaded: (jobId: string) => void;
}) {
  const t = useTranslations("adminPortability.full.import");
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [emptyFile, setEmptyFile] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const uploading = progress !== null;

  async function start(file: File) {
    if (file.size === 0) {
      setEmptyFile(true);
      return;
    }
    setEmptyFile(false);
    setError(null);
    const abort = new AbortController();
    controller.current = abort;
    setProgress({
      phase: "uploading",
      done: resume?.received ?? 0,
      total: file.size,
    });
    try {
      const status = await uploadImportArchive(file, {
        signal: abort.signal,
        onProgress: setProgress,
        resume: resume ?? undefined,
      });
      onUploaded(status.job_id);
    } catch (caught) {
      if (!abort.signal.aborted) setError(caught);
    } finally {
      controller.current = null;
      setProgress(null);
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">{t("uploadDescription")}</p>
      {resume ? (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {t("resume", { received: formatByteCount(resume.received) })}
        </p>
      ) : null}
      <label className="block text-sm font-medium text-slate-700">
        {t("archiveFile")}
        <input
          type="file"
          disabled={uploading}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          className="mt-1 block w-full text-sm"
        />
      </label>
      {emptyFile ? (
        <p role="alert" className="text-sm text-rose-700">
          {t("emptyFile")}
        </p>
      ) : null}
      {error ? <PortabilityErrorAlert error={error} /> : null}
      {progress ? (
        <div className="space-y-1">
          <ProgressBar
            value={progress.done}
            max={progress.total}
            label={t(`phase.${progress.phase}`)}
          />
          <p className="text-xs text-slate-500">
            {t(`phase.${progress.phase}`)} - {formatByteCount(progress.done)} /{" "}
            {formatByteCount(progress.total)}
          </p>
        </div>
      ) : null}
      <div className="flex gap-3">
        <button
          type="button"
          disabled={!file || uploading}
          onClick={() => void start(file as File)}
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-indigo-300"
        >
          {resume ? t("resumeUpload") : t("startUpload")}
        </button>
        {uploading ? (
          <button
            type="button"
            onClick={() => controller.current?.abort()}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            {t("cancelUpload")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
