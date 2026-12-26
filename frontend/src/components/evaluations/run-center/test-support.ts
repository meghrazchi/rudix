/** Fixtures of the run page tests. */

import { ApiClientError } from "@/lib/api/errors";

export function apiError(status: number, code = "unknown_error") {
  return new ApiClientError({
    status,
    code: code as ApiClientError["code"],
    message: "failed",
    details: null,
    requestId: "req-1",
    userMessage: "Something went wrong",
    actionMessage: null,
    retryable: false,
  });
}

export function session(role: string) {
  return {
    state: { session: { role } },
  };
}

export const RUN_ID = "11111111-2222-3333-4444-555555555555";
export const OTHER_ID = "99999999-2222-3333-4444-555555555555";
export const SET_ID = "aaaaaaaa-2222-3333-4444-555555555555";

export function runDetail(patch: Record<string, unknown> = {}) {
  return {
    evaluation_run_id: RUN_ID,
    evaluation_set_id: SET_ID,
    status: "completed",
    engine: "v2",
    outcome: "passed",
    error_code: null,
    failure_reason: null,
    config: {},
    summary: {},
    results: { items: [], total: 0 },
    progress: {
      items_total: 4,
      items_done: 4,
      items_errored: 0,
      targets: [],
    },
    totals: { input_tokens: 10, output_tokens: 5, cost_usd: 0.1 },
    ...patch,
  };
}

export function runItem(patch: Record<string, unknown> = {}) {
  return {
    item_id: "item-1",
    question: "What is it?",
    status: "scored",
    error_code: null,
    attempt: 1,
    duration_ms: 12,
    answer_restricted: false,
    result: {
      generated_answer: "An answer",
      faithfulness_score: 0.5,
      answer_relevance_score: null,
      citation_accuracy_score: 1,
      details: {},
    },
    reviews: [],
    ...patch,
  };
}
