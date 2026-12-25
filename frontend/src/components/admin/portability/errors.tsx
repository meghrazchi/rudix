"use client";

import { useTranslations } from "next-intl";

import { isApiClientError } from "@/lib/api/errors";
import { extractRequestIdFromError } from "@/lib/forbidden";

const KNOWN_CODES = new Set([
  "feature_disabled",
  "reauth_required",
  "passphrase_invalid",
  "date_range_invalid",
  "job_already_running",
  "queue_unavailable",
  "archive_not_available",
  "archive_expired",
  "storage_unavailable",
  "job_not_cancellable",
  "upload_offset_mismatch",
  "upload_too_large",
  "upload_chunk_invalid",
  "upload_closed",
  "upload_checksum_mismatch",
  "import_not_validatable",
  "import_not_applicable",
  "mapping_invalid",
]);

/** Maps an API failure to a key under `adminPortability.full.errors`. */
export function portabilityErrorKey(error: unknown): string {
  if (!isApiClientError(error)) return "generic";
  if (error.status === 429) return "rateLimited";
  if (KNOWN_CODES.has(error.code)) return error.code;
  if (error.status === 401) return "unauthorized";
  if (error.status === 409) return "conflict";
  if (error.status === 410) return "archive_expired";
  if (error.status === 416) return "rangeInvalid";
  if (error.status === 403) return "forbidden";
  if (error.status === 404) return "notFound";
  if (error.status === 503) return "queue_unavailable";
  return "generic";
}

/** Key under `errors` for a failed job; the server text itself is never shown. */
export function jobFailureKey(message: string | null): string {
  return message && KNOWN_CODES.has(message) ? message : "jobFailed";
}

const KNOWN_STAGES = new Set([
  "queued",
  "starting",
  "tables",
  "objects",
  "vectors",
  "graph",
  "finalize",
  "uploading",
  "loading",
  "verifying",
  "verifying_import",
  "creating_organization",
  "applying",
  "rolled_back",
  "completed",
  "failed",
  "cancelled",
  "upload",
  "validation_failed",
]);

/** Key under `stages` for a job stage, or null when it is not known. */
export function stageKey(stage: string): string | null {
  return KNOWN_STAGES.has(stage) ? stage : null;
}

export function PortabilityErrorAlert({ error }: { error: unknown }) {
  const t = useTranslations("adminPortability.full");
  const requestId = extractRequestIdFromError(error);
  return (
    <div
      role="alert"
      className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-4 py-3 text-sm"
    >
      <p>{t(`errors.${portabilityErrorKey(error)}`)}</p>
      {requestId ? (
        <p className="text-app-danger mt-1 text-[13px]">
          {t("requestId", { id: requestId })}
        </p>
      ) : null}
    </div>
  );
}
