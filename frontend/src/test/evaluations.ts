import { ApiClientError } from "@/lib/api/errors";
import type {
  RunDetail,
  RunItem,
  RunSummaryRow,
  Schedule,
} from "@/lib/api/evaluation-runs";
import type {
  EvaluationQuestionResponse,
  EvaluationRunResultResponse,
  EvaluationSetResponse,
} from "@/lib/api/evaluations";

/** A refusal of the server with its reason. */
export function codedError(code: string, status = 409): ApiClientError {
  return new ApiClientError({
    status,
    code: code as never,
    message: code,
    details: null,
    requestId: null,
    userMessage: "Refused",
    actionMessage: null,
    retryable: false,
  });
}

/** Records of the evaluation routes with only what a test cares about. */

const DAY = "2026-12-0";

export function questionSet(
  patch: Partial<EvaluationSetResponse> = {},
): EvaluationSetResponse {
  return {
    evaluation_set_id: "set-1",
    name: "Policies",
    description: "Holiday rules",
    status: "published",
    version: 3,
    scope: {},
    question_count: 2,
    created_at: `${DAY}1T08:00:00Z`,
    updated_at: `${DAY}1T08:00:00Z`,
    ...patch,
  };
}

export function question(
  patch: Partial<EvaluationQuestionResponse> = {},
): EvaluationQuestionResponse {
  return {
    evaluation_question_id: "q-1",
    evaluation_set_id: "set-1",
    question: "How many days off?",
    expected_answer: "30 days",
    created_at: `${DAY}1T08:00:00Z`,
    updated_at: `${DAY}1T08:00:00Z`,
    ...patch,
  } as EvaluationQuestionResponse;
}

export function runRow(patch: Partial<RunSummaryRow> = {}): RunSummaryRow {
  return {
    evaluation_run_id: "run-1",
    evaluation_set_id: "set-1",
    run_name: "Friday check",
    status: "completed",
    summary: { overall_score: 0.8 },
    started_at: `${DAY}5T08:00:00Z`,
    completed_at: `${DAY}5T08:10:00Z`,
    created_at: `${DAY}5T08:00:00Z`,
    updated_at: `${DAY}5T08:10:00Z`,
    engine: "v2",
    ...patch,
  } as RunSummaryRow;
}

export function runDetail(patch: Partial<RunDetail> = {}): RunDetail {
  return {
    evaluation_run_id: "run-1",
    evaluation_set_id: "set-1",
    status: "completed",
    config: { run_name: "Friday check" },
    summary: {
      overall_score: 0.8,
      question_total_count: 10,
      question_success_count: 9,
    },
    started_at: `${DAY}5T08:00:00Z`,
    created_at: `${DAY}5T08:00:00Z`,
    updated_at: `${DAY}5T08:10:00Z`,
    engine: "v2",
    results: page([]),
    ...patch,
  } as RunDetail;
}

export function runResult(
  patch: Partial<EvaluationRunResultResponse> = {},
): EvaluationRunResultResponse {
  return {
    evaluation_result_id: "result-1",
    evaluation_question_id: "q-1",
    question: "How many days off?",
    status: "completed",
    generated_answer: "30 days",
    answer_restricted: false,
    created_at: `${DAY}5T08:00:00Z`,
    updated_at: `${DAY}5T08:00:00Z`,
    ...patch,
  } as EvaluationRunResultResponse;
}

export function runItem(patch: Partial<RunItem> = {}): RunItem {
  return {
    item_id: "item-1",
    question_id: "q-1",
    question: "How many days off?",
    status: "scored",
    attempt: 1,
    answer_restricted: false,
    ...patch,
  } as RunItem;
}

export function schedule(patch: Partial<Schedule> = {}): Schedule {
  return {
    schedule_id: "plan-1",
    evaluation_set_id: "set-1",
    name: "Every night",
    cron: "0 3 * * *",
    timezone: "Europe/Berlin",
    enabled: true,
    next_run_at: `${DAY}9T03:00:00Z`,
    ...patch,
  } as Schedule;
}

export function page<Item>(items: Item[], total = items.length) {
  return { items, total, limit: 200, offset: 0 };
}

export const flags = (values: Record<string, boolean> = {}) => ({
  flags: values,
});
