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
  if (error.status === 403) return "forbidden";
  if (error.status === 404) return "notFound";
  if (error.status === 503) return "queue_unavailable";
  return "generic";
}

export function PortabilityErrorAlert({ error }: { error: unknown }) {
  const t = useTranslations("adminPortability.full");
  const requestId = extractRequestIdFromError(error);
  return (
    <div
      role="alert"
      className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
    >
      <p>{t(`errors.${portabilityErrorKey(error)}`)}</p>
      {requestId ? (
        <p className="mt-1 text-xs text-rose-700">
          {t("requestId", { id: requestId })}
        </p>
      ) : null}
    </div>
  );
}
