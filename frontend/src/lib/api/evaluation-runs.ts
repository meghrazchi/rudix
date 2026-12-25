/** Typed client of the 1.8.0 evaluation run routes (R18-09, R18-11). */

import { apiRequest, apiRequestVoid } from "@/lib/api/request";
import type { components } from "@/lib/api/generated/schema";
import type {
  EvaluationRunDetailResponse,
  EvaluationRunListResponse,
} from "@/lib/api/evaluations";

type Schemas = components["schemas"];

export type RunDetail = EvaluationRunDetailResponse;
export type RunList = EvaluationRunListResponse;
export type RunSummaryRow = RunList["items"][number];
export type RunItem = Schemas["RunItemResponse"];
export type RunItemList = Schemas["RunItemListResponse"];
export type RunItemReview = Schemas["RunItemReview"];
export type RunAction = Schemas["RunActionResponse"];
export type DryRun = Schemas["RunDryRunResponse"];
export type ReferenceRun = Schemas["ReferenceRunResponse"];
export type ComparisonItemList = Schemas["ComparisonItemListResponse"];
export type CalibrationStatus = Schemas["CalibrationStatusResponse"];
export type CalibrationExample = Schemas["CalibrationExampleResponse"];
export type CalibrationExampleList = Schemas["CalibrationExampleListResponse"];
export type CalibrationExampleInput = Schemas["CalibrationExampleRequest"];
export type Schedule = Schemas["ScheduleResponse"];
export type ScheduleList = Schemas["ScheduleListResponse"];
export type ScheduleCreate = Omit<
  Schemas["ScheduleCreateRequest"],
  "config"
> & {
  config?: RunOptions;
};
export type ScheduleUpdate = Omit<Schemas["ScheduleUpdateRequest"], "config">;

/** Run settings the dialogs send; everything else keeps the server default. */
export type RunOptions = {
  run_name?: string;
  top_k?: number;
  rerank?: boolean;
  trials?: number;
  executor?: "legacy_rag" | "chat_pipeline" | "agent_task";
  dataset_version?: number;
  split?: "test" | "dev" | "all";
  max_cost_usd?: number;
  allow_draft?: boolean;
  metric_options?: Record<string, boolean | string>;
  comparison_targets?: { chunking_profile_id: string }[];
};

export type ComparisonMetric = {
  n: number;
  reference?: number | null;
  candidate?: number | null;
  difference: number | null;
  ci: { low: number; high: number } | null;
  p_value: number | null;
  regression?: boolean;
  improvement?: boolean;
  insufficient_data?: boolean;
  not_comparable_reason?: string;
};

export type Comparison = {
  reference_run_id: string;
  candidate_run_id: string;
  fingerprint_differences: {
    field: string;
    reference: unknown;
    candidate: unknown;
  }[];
  comparable: boolean;
  items: Record<string, number>;
  metrics: Record<string, ComparisonMetric>;
};

export type ItemFilters = {
  status?: string;
  target?: number;
  tag?: string;
  changed?: "any" | "regressed" | "fixed";
  reference_run_id?: string;
  cursor?: string;
  limit?: number;
};

const RUNS = "/evaluations/runs";
const runPath = (runId: string) => `${RUNS}/${encodeURIComponent(runId)}`;
const setPath = (setId: string) =>
  `/evaluation-sets/${encodeURIComponent(setId)}/reference-run`;

export function listRuns(
  params: {
    evaluation_set_id?: string;
    status?: string;
    limit?: number;
    offset?: number;
  } = {},
): Promise<RunList> {
  return apiRequest<RunList>(RUNS, { query: params });
}

export function getRun(runId: string): Promise<RunDetail> {
  return apiRequest<RunDetail>(runPath(runId), {
    query: { limit: 20, offset: 0 },
  });
}

export function dryRun(
  evaluationSetId: string,
  config: RunOptions,
): Promise<DryRun> {
  return apiRequest<DryRun>("/evaluations/run", {
    method: "POST",
    json: { evaluation_set_id: evaluationSetId, config, dry_run: true },
  });
}

export function startRun(
  evaluationSetId: string,
  config: RunOptions,
  idempotencyKey: string,
): Promise<{ evaluation_run_id: string; replayed?: boolean }> {
  return apiRequest("/evaluations/run", {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    json: { evaluation_set_id: evaluationSetId, config },
  });
}

export function runAction(
  runId: string,
  action: "cancel" | "retry" | "rerun",
): Promise<RunAction> {
  return apiRequest<RunAction>(`${runPath(runId)}/${action}`, {
    method: "POST",
  });
}

export function exportRun(
  runId: string,
  format: "csv" | "json",
): Promise<Blob> {
  return apiRequest<Blob>(`${runPath(runId)}/export`, {
    query: { format },
    responseType: "blob",
  });
}

export function listRunItems(
  runId: string,
  filters: ItemFilters,
): Promise<RunItemList> {
  return apiRequest<RunItemList>(`${runPath(runId)}/items`, { query: filters });
}

export function reviewItem(
  runId: string,
  itemId: string,
  review: { metric: string; score: number; reason: string },
): Promise<RunItemReview> {
  return apiRequest<RunItemReview>(
    `${runPath(runId)}/items/${encodeURIComponent(itemId)}/review`,
    { method: "POST", json: review },
  );
}

export function getComparison(
  runId: string,
  referenceRunId?: string,
): Promise<Comparison> {
  return apiRequest<Comparison>(`${runPath(runId)}/comparison`, {
    query: { reference_run_id: referenceRunId },
  });
}

export function listChangedItems(
  runId: string,
  params: {
    reference_run_id?: string;
    change?: "regressed" | "fixed";
    after?: string;
    limit?: number;
  },
): Promise<ComparisonItemList> {
  return apiRequest<ComparisonItemList>(`${runPath(runId)}/comparison/items`, {
    query: params,
  });
}

export function getReferenceRun(setId: string): Promise<ReferenceRun> {
  return apiRequest<ReferenceRun>(setPath(setId));
}

export function setReferenceRun(
  setId: string,
  runId: string | null,
): Promise<ReferenceRun> {
  return apiRequest<ReferenceRun>(setPath(setId), {
    method: "PUT",
    json: { run_id: runId },
  });
}

const CALIBRATION = "/evaluations/calibration";

export function getCalibration(): Promise<CalibrationStatus> {
  return apiRequest<CalibrationStatus>(CALIBRATION);
}

export function listCalibrationExamples(
  afterId?: string,
): Promise<CalibrationExampleList> {
  return apiRequest<CalibrationExampleList>(`${CALIBRATION}/examples`, {
    query: { after_id: afterId, limit: 20 },
  });
}

export function addCalibrationExample(
  example: CalibrationExampleInput,
): Promise<CalibrationExample> {
  return apiRequest<CalibrationExample>(`${CALIBRATION}/examples`, {
    method: "POST",
    json: example,
  });
}

export function deleteCalibrationExample(exampleId: string): Promise<void> {
  return apiRequestVoid(
    `${CALIBRATION}/examples/${encodeURIComponent(exampleId)}`,
    { method: "DELETE" },
  );
}

export function startCalibration(): Promise<{ calibration_id: string }> {
  return apiRequest(`${CALIBRATION}/run`, { method: "POST" });
}

const SCHEDULES = "/evaluations/schedules";
const schedulePath = (id: string) => `${SCHEDULES}/${encodeURIComponent(id)}`;

export function listSchedules(afterId?: string): Promise<ScheduleList> {
  return apiRequest<ScheduleList>(SCHEDULES, {
    query: { after_id: afterId, limit: 20 },
  });
}

export function createSchedule(payload: ScheduleCreate): Promise<Schedule> {
  return apiRequest<Schedule>(SCHEDULES, { method: "POST", json: payload });
}

export function updateSchedule(
  scheduleId: string,
  payload: ScheduleUpdate,
): Promise<Schedule> {
  return apiRequest<Schedule>(schedulePath(scheduleId), {
    method: "PATCH",
    json: payload,
  });
}

export function deleteSchedule(scheduleId: string): Promise<void> {
  return apiRequestVoid(schedulePath(scheduleId), { method: "DELETE" });
}
