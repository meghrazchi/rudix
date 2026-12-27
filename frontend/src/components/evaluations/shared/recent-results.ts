import type { RunSummaryRow } from "@/lib/api/evaluation-runs";
import { isActiveRun, record } from "@/lib/evaluations/run-format";

/** Mean quality score of a run from 0 to 1, or null when there is none. */
export function overallScore(run: { summary?: unknown }): number | null {
  const value = record(run.summary).overall_score;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export type SetResult = {
  /** A check that has not finished yet. */
  runningId: string | null;
  /** The last finished check. */
  last: RunSummaryRow | null;
  score: number | null;
  /** Difference to the finished check before it; null without two scores. */
  change: number | null;
};

const NOTHING: SetResult = {
  runningId: null,
  last: null,
  score: null,
  change: null,
};

/** The last result of every set in a list of runs, newest first. */
export function resultsBySet(
  runs: readonly RunSummaryRow[],
): Map<string, SetResult> {
  const results = new Map<string, SetResult>();
  for (const run of runs) {
    const known = results.get(run.evaluation_set_id) ?? NOTHING;
    let next = known;
    if (isActiveRun(run.status)) {
      next = { ...known, runningId: known.runningId ?? run.evaluation_run_id };
    } else if (!known.last) {
      next = { ...known, last: run, score: overallScore(run) };
    } else if (known.score !== null && known.change === null) {
      const before = overallScore(run);
      if (before !== null) next = { ...known, change: known.score - before };
    }
    results.set(run.evaluation_set_id, next);
  }
  return results;
}
