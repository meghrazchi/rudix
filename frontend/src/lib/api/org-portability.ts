import { z } from "zod";

import { isApiClientError } from "@/lib/api/errors";
import { REAUTH_HEADER } from "@/lib/api/model-credentials";
import { apiRequest } from "@/lib/api/request";
import {
  apiStreamToSink,
  type StreamProgress,
  type StreamSink,
} from "@/lib/api/request-stream";
import {
  importJobViewSchema,
  jobAcceptedSchema,
  portabilityJobListSchema,
  portabilityJobSchema,
  uploadStatusSchema,
  type ExportFormValues,
  type ImportJobView,
  type ImportUploadStatus,
  type OrgPortabilityJob,
  type OrgPortabilityJobList,
} from "@/lib/schemas/org-portability";

// Full organization export and import client (1.7.0, R17-10). The F186 calls
// stay in `workspace-portability.ts`. Passphrases are sent once and never
// retried, cached or logged.

const BASE = "/admin/portability";
const IMPORTS = `${BASE}/imports`;
const NO_RETRY = { retry: false, authRetry: "never" } as const;

export type FullExportRequest = {
  passphrase: string;
  options: {
    strict: boolean;
    freeze: boolean;
    include_objects: boolean;
    include_vectors: boolean;
    include_graph: boolean;
    exclude_evaluation_results: boolean;
    date_from: string | null;
    date_to: string | null;
    date_scopes: string[];
  };
};

export function buildFullExportRequest(
  values: ExportFormValues,
): FullExportRequest {
  return {
    passphrase: values.passphrase,
    options: {
      strict: values.strict,
      freeze: values.freeze,
      include_objects: values.includeObjects,
      include_vectors: values.includeVectors,
      include_graph: values.includeGraph,
      exclude_evaluation_results: values.excludeEvaluationResults,
      date_from: values.dateFrom ? `${values.dateFrom}T00:00:00Z` : null,
      date_to: values.dateTo ? `${values.dateTo}T23:59:59Z` : null,
      date_scopes: values.dateScopes,
    },
  };
}

export async function listOrgPortabilityJobs(query?: {
  limit?: number;
  offset?: number;
}): Promise<OrgPortabilityJobList> {
  return portabilityJobListSchema.parse(
    await apiRequest<unknown>(`${BASE}/jobs`, { query }),
  );
}

export async function getOrgPortabilityJob(
  jobId: string,
): Promise<OrgPortabilityJob> {
  const data = await apiRequest<unknown>(
    `${BASE}/jobs/${encodeURIComponent(jobId)}`,
  );
  return portabilityJobSchema.parse(data);
}

/** Needs a single-use re-auth token (X-Rudix-Reauth); a new one for every export. */
export async function createFullExport(
  request: FullExportRequest,
  reauthToken?: string | null,
): Promise<OrgPortabilityJob> {
  const data = await apiRequest<unknown>(`${BASE}/exports`, {
    method: "POST",
    headers: reauthToken ? { [REAUTH_HEADER]: reauthToken } : {},
    json: { kind: "full", ...request },
    ...NO_RETRY,
  });
  return portabilityJobSchema.parse(data);
}

export async function downloadFullExport(jobId: string): Promise<Blob> {
  return apiRequest<Blob>(
    `${BASE}/exports/${encodeURIComponent(jobId)}/download`,
    {
      responseType: "blob",
      retry: false,
    },
  );
}

/** Streams the archive into a save-file handle; never buffered in memory. */
export async function downloadFullExportToSink(
  jobId: string,
  sink: StreamSink,
  options: {
    signal?: AbortSignal;
    onProgress?: (progress: StreamProgress) => void;
  } = {},
): Promise<number> {
  return apiStreamToSink(
    `${BASE}/exports/${encodeURIComponent(jobId)}/download`,
    sink,
    options,
  );
}

export async function cancelPortabilityJob(
  jobId: string,
): Promise<OrgPortabilityJob> {
  const data = await apiRequest<unknown>(
    `${BASE}/jobs/${encodeURIComponent(jobId)}/cancel`,
    {
      method: "POST",
      ...NO_RETRY,
    },
  );
  return jobAcceptedSchema.parse(data).job;
}

export async function createImportUpload(
  totalSize: number,
  signal?: AbortSignal,
): Promise<ImportUploadStatus> {
  const data = await apiRequest<unknown>(`${IMPORTS}/uploads`, {
    method: "POST",
    json: { total_size: totalSize },
    signal,
    ...NO_RETRY,
  });
  return uploadStatusSchema.parse(data);
}

export async function appendImportChunk(
  jobId: string,
  offset: number,
  chunk: Blob,
  signal?: AbortSignal,
): Promise<ImportUploadStatus> {
  const data = await apiRequest<unknown>(
    `${IMPORTS}/${encodeURIComponent(jobId)}/chunks`,
    {
      method: "PUT",
      query: { offset },
      headers: { "Content-Type": "application/octet-stream" },
      body: chunk,
      signal,
      ...NO_RETRY,
    },
  );
  return uploadStatusSchema.parse(data);
}

export async function finalizeImportUpload(
  jobId: string,
  body: { total_size: number; sha256: string },
  signal?: AbortSignal,
): Promise<ImportUploadStatus> {
  const data = await apiRequest<unknown>(
    `${IMPORTS}/${encodeURIComponent(jobId)}/finalize`,
    {
      method: "POST",
      json: body,
      signal,
      ...NO_RETRY,
    },
  );
  return uploadStatusSchema.parse(data);
}

export async function validateImport(
  jobId: string,
  passphrase: string,
): Promise<OrgPortabilityJob> {
  const data = await apiRequest<unknown>(
    `${IMPORTS}/${encodeURIComponent(jobId)}/validate`,
    {
      method: "POST",
      json: { passphrase },
      ...NO_RETRY,
    },
  );
  return jobAcceptedSchema.parse(data).job;
}

export type ImportApplyRequest = {
  passphrase: string;
  mapping?: Record<string, unknown> | null;
  allow_existing?: string[];
  send_set_password_emails?: boolean;
};

export async function applyImport(
  jobId: string,
  body: ImportApplyRequest,
): Promise<OrgPortabilityJob> {
  const data = await apiRequest<unknown>(
    `${IMPORTS}/${encodeURIComponent(jobId)}/apply`,
    {
      method: "POST",
      json: body,
      ...NO_RETRY,
    },
  );
  return jobAcceptedSchema.parse(data).job;
}

export async function getImportJob(jobId: string): Promise<ImportJobView> {
  const data = await apiRequest<unknown>(
    `${IMPORTS}/${encodeURIComponent(jobId)}`,
  );
  return importJobViewSchema.parse(data);
}

const NIL_UUID = "00000000-0000-0000-0000-000000000000";

/**
 * The import routes answer a bare 404 ("Not Found", no error code) while
 * ORG_IMPORT_API_ENABLED is off, and a coded `not_found` once enabled for an
 * unknown job. Probing a nil id tells them apart without side effects.
 */
export async function probeImportApiEnabled(): Promise<boolean> {
  try {
    await getImportJob(NIL_UUID);
    return true;
  } catch (error) {
    if (isApiClientError(error) && error.status === 404) {
      return isCodedNotFound(error.details);
    }
    throw error;
  }
}

function isCodedNotFound(details: unknown): boolean {
  return z.object({ code: z.literal("not_found") }).safeParse(details).success;
}

export function readExpectedOffset(error: unknown): number | null {
  if (!isApiClientError(error) || error.status !== 409) return null;
  if (error.code !== "upload_offset_mismatch") return null;
  const parsed = z
    .object({ expected_offset: z.number().int().min(0) })
    .safeParse(error.details);
  return parsed.success ? parsed.data.expected_offset : null;
}
