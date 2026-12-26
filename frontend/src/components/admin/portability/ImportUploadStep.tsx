"use client";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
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
      <p className="text-app-ink-muted text-sm">{t("uploadDescription")}</p>
      {resume ? (
        <Notice tone="warning">
          {t("resume", { received: formatByteCount(resume.received) })}
        </Notice>
      ) : null}
      <Field label={t("archiveFile")} error={emptyFile ? t("emptyFile") : null}>
        <Input
          type="file"
          disabled={uploading}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </Field>
      {error ? <PortabilityErrorAlert error={error} /> : null}
      {progress ? (
        <div className="space-y-1">
          <ProgressBar
            value={progress.done}
            max={progress.total}
            label={t(`phase.${progress.phase}`)}
          />
          <p className="text-app-ink-subtle text-sm">
            {t(`phase.${progress.phase}`)} - {formatByteCount(progress.done)} /{" "}
            {formatByteCount(progress.total)}
          </p>
        </div>
      ) : null}
      <div className="flex gap-3">
        <Button
          disabled={!file || uploading}
          onClick={() => void start(file as File)}
          variant="primary"
        >
          {resume ? t("resumeUpload") : t("startUpload")}
        </Button>
        {uploading ? (
          <Button onClick={() => controller.current?.abort()}>
            {t("cancelUpload")}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
