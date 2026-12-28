import type { RunItem } from "@/lib/api/evaluation-runs";
import type { EvaluationRunResultResponse } from "@/lib/api/evaluations";
import { record, text, type JsonRecord } from "@/lib/evaluations/run-format";

/** How one question went, worst first. */
export const QUESTION_STATES = [
  "error",
  "failed",
  "checked",
  "passed",
  "skipped",
  "running",
  "waiting",
] as const;
export type QuestionState = (typeof QUESTION_STATES)[number];

export type QuestionRow = {
  id: string;
  question: string;
  state: QuestionState;
  /** Mean of the scores below, or null without any. */
  score: number | null;
  scores: {
    retrieval: number | null;
    citations: number | null;
    faithfulness: number | null;
    relevance: number | null;
  };
  answer: string;
  /** The person may not open the sources of this answer. */
  restricted: boolean;
  durationMs: number | null;
  /** What went wrong, from the server. */
  problem: string;
  details: JsonRecord;
  /** The record of the newer run engine; it can be reviewed. */
  item: RunItem | null;
};

type Scored = {
  retrieval_score?: number | null;
  citation_accuracy_score?: number | null;
  faithfulness_score?: number | null;
  answer_relevance_score?: number | null;
};

function scoresOf(result: Scored) {
  const scores = {
    retrieval: result.retrieval_score ?? null,
    citations: result.citation_accuracy_score ?? null,
    faithfulness: result.faithfulness_score ?? null,
    relevance: result.answer_relevance_score ?? null,
  };
  const known = Object.values(scores).filter((value) => value !== null);
  const score = known.length
    ? known.reduce((sum, value) => sum + value, 0) / known.length
    : null;
  return { scores, score };
}

const PASS = 0.5;
const SIGNALS = [
  ["judge", "correctness"],
  ["answer", "correctness"],
  ["retrieval", "hit_rate_at_k"],
] as const;

/**
 * The pass rule of the server's comparison (comparison/report.py, `passed`),
 * read from the stored metrics: refused only when expected, nothing forbidden,
 * and the first known correctness signal is at least one half. Null when the
 * metrics are not there, so nothing is claimed.
 */
export function passedOf(details: JsonRecord): boolean | null {
  const metrics = record(details.metrics_v2);
  if (Object.keys(metrics).length === 0) return null;
  const refusal = record(metrics.refusal);
  if (
    "refused" in refusal &&
    Boolean(refusal.expected_refuse) !== Boolean(refusal.refused)
  ) {
    return false;
  }
  const violation = record(metrics.answer).forbidden_content_violation;
  if (typeof violation === "number" && violation >= PASS) return false;
  for (const [family, name] of SIGNALS) {
    const value = record(metrics[family])[name];
    if (typeof value === "number") return value >= PASS;
  }
  return true;
}

/** One result of a run of the earlier engine. */
export function rowOfResult(result: EvaluationRunResultResponse): QuestionRow {
  return {
    id: result.evaluation_result_id,
    question: result.question,
    state: result.status === "failed" ? "error" : "checked",
    ...scoresOf(result),
    answer: result.generated_answer ?? "",
    restricted: result.answer_restricted === true,
    durationMs: result.latency_ms ?? null,
    problem: result.failure_reason ?? "",
    details: record(result.details),
    item: null,
  };
}

const ITEM_STATE: Record<string, QuestionState> = {
  pending: "waiting",
  running: "running",
  errored: "error",
  skipped: "skipped",
};

/** One item of a run of the newer engine. */
export function rowOfItem(item: RunItem): QuestionRow {
  const details = record(item.result?.details);
  const passed = passedOf(details);
  return {
    id: item.item_id,
    question: item.question,
    state:
      ITEM_STATE[item.status] ??
      (passed === null ? "checked" : passed ? "passed" : "failed"),
    ...scoresOf(item.result ?? {}),
    answer: text(item.result?.generated_answer),
    restricted: item.answer_restricted,
    durationMs: item.duration_ms ?? null,
    problem: item.error_code ?? "",
    details,
    item,
  };
}

/** Problems first, then the lowest scores. */
export function worstFirst(rows: readonly QuestionRow[]): QuestionRow[] {
  const rank = (row: QuestionRow) => QUESTION_STATES.indexOf(row.state);
  return [...rows].sort(
    (a, b) => rank(a) - rank(b) || (a.score ?? 2) - (b.score ?? 2),
  );
}
