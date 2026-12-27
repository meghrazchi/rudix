"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PassMarkResult } from "@/components/evaluations/pass-marks/PassMarkResult";
import { useRunTitle } from "@/components/evaluations/runs/use-run-title";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { listRuns } from "@/lib/api/evaluation-runs";
import {
  listQualityGateRuns,
  triggerQualityGateRun,
  type QualityGateResponse,
} from "@/lib/api/quality-gates";
import { queryKeys } from "@/lib/api/query";
import { listSafetyEvalRuns } from "@/lib/api/safety-evals";

/** Results of one pass mark, and the form that tests a finished check. */
export function PassMarkDrawer({
  mark,
  setId,
  onClose,
}: {
  mark: QualityGateResponse;
  setId: string;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.passMarks");
  const { canManage } = useEvaluationAccess();
  const gateId = mark.quality_gate_id;
  const key = [...queryKeys.evaluations.passMarks("runs"), gateId];
  const results = useQuery({
    queryKey: key,
    queryFn: () => listQualityGateRuns(gateId, { limit: 20 }),
  });
  return (
    <Drawer open size="lg" title={mark.name} onClose={onClose}>
      <div className="space-y-6">
        {canManage ? (
          <TestForm mark={mark} setId={setId} resultsKey={key} />
        ) : null}
        <section aria-label={t("results")}>
          <h3 className="text-app-ink mb-2 font-semibold">{t("results")}</h3>
          <SectionState
            isLoading={results.isLoading}
            error={results.error}
            onRetry={() => void results.refetch()}
            isEmpty={results.data?.items.length === 0}
            emptyTitle={t("noResults")}
          >
            <ul>
              {results.data?.items.map((result) => (
                <PassMarkResult
                  key={result.gate_run_id}
                  result={result}
                  resultsKey={key}
                />
              ))}
            </ul>
          </SectionState>
        </section>
      </div>
    </Drawer>
  );
}

function TestForm({
  mark,
  setId,
  resultsKey,
}: {
  mark: QualityGateResponse;
  setId: string;
  resultsKey: readonly unknown[];
}) {
  const t = useTranslations("evaluations.passMarks");
  const title = useRunTitle();
  const errorText = useErrorText();
  const client = useQueryClient();
  const [runId, setRunId] = useState("");
  const [safetyId, setSafetyId] = useState("");
  const needsSafety = typeof mark.thresholds.safety_pass_rate_min === "number";
  const params = { evaluation_set_id: setId, status: "completed", limit: 50 };
  const runs = useQuery({
    queryKey: queryKeys.evaluations.runs(params),
    queryFn: () => listRuns(params),
  });
  const safety = useQuery({
    queryKey: ["evaluations", "safety-runs"],
    queryFn: () => listSafetyEvalRuns({ limit: 20 }),
    enabled: needsSafety,
  });
  const test = useMutation({
    mutationFn: () =>
      triggerQualityGateRun(mark.quality_gate_id, {
        evaluation_run_id: runId || null,
        safety_eval_run_id: safetyId || null,
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: resultsKey }),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        test.mutate();
      }}
    >
      <Field label={t("run")}>
        <Select
          value={runId}
          onChange={(event) => setRunId(event.target.value)}
        >
          <option value="">{t("chooseRun")}</option>
          {runs.data?.items.map((run) => (
            <option key={run.evaluation_run_id} value={run.evaluation_run_id}>
              {title(run)}
            </option>
          ))}
        </Select>
      </Field>
      {needsSafety ? (
        <Field label={t("safetyRun")} hint={t("safetyHint")}>
          <Select
            value={safetyId}
            onChange={(event) => setSafetyId(event.target.value)}
          >
            <option value="">{t("chooseRun")}</option>
            {safety.data?.items.map((run) => (
              <option key={run.run_id} value={run.run_id}>
                {title({ run_name: null, created_at: run.created_at })}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      {test.error || runs.error || safety.error ? (
        <p role="alert" className="text-app-danger">
          {errorText(test.error ?? runs.error ?? safety.error)}
        </p>
      ) : null}
      <Button
        type="submit"
        loading={test.isPending}
        disabled={!runId && !safetyId}
      >
        {t("test")}
      </Button>
    </form>
  );
}
