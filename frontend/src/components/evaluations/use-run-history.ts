"use client";

/**
 * Run history from the server, merged with the browser's older history. The browser rows
 * are read once so nothing disappears for one release; a server row wins over them.
 */

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { readEvaluationRunHistory } from "@/components/evaluations/evaluation-history-storage";
import {
  buildRunListItemFromDetail,
  type EvaluationRunHistoryRecord,
} from "@/components/evaluations/evaluation-view-model";
import { listRuns, type RunSummaryRow } from "@/lib/api/evaluation-runs";
import type {
  EvaluationRunDetailResponse,
  EvaluationSetResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";

const HISTORY_LIMIT = 30;

function fromServer(
  row: RunSummaryRow,
  sets: EvaluationSetResponse[],
): EvaluationRunHistoryRecord {
  const run = {
    ...row,
    config: { run_name: row.run_name },
    results: [],
  } as unknown as EvaluationRunDetailResponse;
  const dataset =
    sets.find((set) => set.evaluation_set_id === row.evaluation_set_id) ?? null;
  return buildRunListItemFromDetail({ run, dataset, source: "history" });
}

export function useRunHistory(
  sets: EvaluationSetResponse[],
): EvaluationRunHistoryRecord[] {
  const [local] = useState(() => readEvaluationRunHistory());
  const server = useQuery({
    queryKey: queryKeys.evaluations.runs({ history: HISTORY_LIMIT }),
    queryFn: () => listRuns({ limit: HISTORY_LIMIT }),
  });

  return useMemo(() => {
    const rows = new Map(local.map((row) => [row.runId, row]));
    for (const row of server.data?.items ?? []) {
      rows.set(row.evaluation_run_id, fromServer(row, sets));
    }
    return [...rows.values()];
  }, [local, server.data, sets]);
}
