import { ApiClientError } from "@/lib/api/errors";
import type { OrgPortabilityJob } from "@/lib/schemas/org-portability";

export function apiError(
  status: number,
  code: string,
  details: unknown = null,
  requestId: string | null = null,
): ApiClientError {
  return new ApiClientError({
    status,
    code,
    message: code,
    details,
    requestId,
    userMessage: code,
    actionMessage: null,
    retryable: false,
  });
}

export function makeJob(
  overrides: Partial<OrgPortabilityJob> = {},
): OrgPortabilityJob {
  return {
    job_id: "job-1",
    job_type: "export",
    status: "running",
    kind: "full",
    stage: "tables",
    progress: {
      tables_total: 10,
      tables_done: 4,
      rows: 120,
      objects: 3,
      bytes: 2048,
    },
    cancel_requested_at: null,
    archive_sha256: null,
    format_version: null,
    target_organization_id: null,
    artifact_filename: null,
    artifact_size_bytes: null,
    error_message: null,
    created_at: "2026-12-01T10:00:00Z",
    expires_at: null,
    completed_at: null,
    download_available: false,
    validation_errors: [],
    warnings: [],
    parameters: {},
    ...overrides,
  };
}

export function jobList(...items: OrgPortabilityJob[]) {
  return { items, total: items.length, limit: 25, offset: 0 };
}
