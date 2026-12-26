"use client";

/** Run history from the server. */

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";

import { dropStoredRunHistory } from "@/components/evaluations/evaluation-history-storage";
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
  useEffect(dropStoredRunHistory, []);
  const server = useQuery({
    queryKey: queryKeys.evaluations.runs({ history: HISTORY_LIMIT }),
    queryFn: () => listRuns({ limit: HISTORY_LIMIT }),
  });

  return useMemo(
    () => (server.data?.items ?? []).map((row) => fromServer(row, sets)),
    [server.data, sets],
  );
}
