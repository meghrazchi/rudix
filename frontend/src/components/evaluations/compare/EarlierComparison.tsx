"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import {
  MetricChanges,
  type MetricChange,
} from "@/components/evaluations/compare/MetricChanges";
import { rowOfResult } from "@/components/evaluations/run/question-row";
import { PagedTable } from "@/components/evaluations/shared/PagedTable";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { useScoreText } from "@/components/evaluations/shared/words";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import {
  compareEvaluationRuns,
  exportComparison,
  type CaseComparisonRow,
  type RunComparisonResponse,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import { downloadBlob, shortId } from "@/lib/evaluations/run-format";

const CHANGES = ["worse", "better", "same"] as const;
type Change = (typeof CHANGES)[number];

const changeOf = (row: CaseComparisonRow): Change =>
  row.regression ? "worse" : row.improvement ? "better" : "same";

function changesOf(report: RunComparisonResponse): MetricChange[] {
  return report.metric_deltas.map((delta) => ({
    metric: delta.metric,
    before: delta.run_a_value ?? null,
    after: delta.run_b_value ?? null,
    difference: delta.delta ?? null,
    verdict: delta.is_regression
      ? "worse"
      : delta.is_improvement
        ? "better"
        : "same",
  }));
}

/** Two checks when at least one is of the earlier engine. */
export function EarlierComparison({
  runId,
  referenceRunId,
}: {
  runId: string;
  referenceRunId: string;
}) {
  const t = useTranslations("evaluations.compare");
  const scoreText = useScoreText();
  const { read, write } = useUrlState();
  const show = CHANGES.find((change) => change === read("show")) ?? null;
  const comparison = useQuery({
    queryKey: queryKeys.evaluations.compare(referenceRunId, runId),
    queryFn: () => compareEvaluationRuns(referenceRunId, runId),
  });
  const errorText = useErrorText();
  const download = useMutation({
    mutationFn: async (format: "csv" | "json") =>
      downloadBlob(
        await exportComparison(referenceRunId, runId, format),
        `comparison-${shortId(referenceRunId)}-${shortId(runId)}.${format}`,
      ),
  });
  const report = comparison.data;
  const rows = (report?.cases ?? [])
    .filter((row) => !show || changeOf(row) === show)
    .sort(
      (a, b) => CHANGES.indexOf(changeOf(a)) - CHANGES.indexOf(changeOf(b)),
    );
  const outcome = (result: CaseComparisonRow["run_a"]) => {
    if (!result) return t("notAsked");
    const row = rowOfResult(result);
    return row.state === "error" ? t("didNotWork") : scoreText(row.score);
  };
  return (
    <SectionState
      isLoading={comparison.isLoading}
      error={comparison.error}
      onRetry={() => void comparison.refetch()}
    >
      {report ? (
        <div className="space-y-8">
          <Section
            title={t("questions")}
            description={t("counts", {
              worse: report.regression_count,
              better: report.improvement_count,
              total: report.total_cases,
            })}
            actions={(["csv", "json"] as const).map((format) => (
              <Button
                key={format}
                disabled={download.isPending}
                onClick={() => download.mutate(format)}
              >
                {t(`export.${format}`)}
              </Button>
            ))}
          >
            {download.error ? (
              <div className="mb-3">
                <Notice tone="danger">{errorText(download.error)}</Notice>
              </div>
            ) : null}
            <PagedTable<CaseComparisonRow>
              label={t("questions")}
              rows={rows}
              rowId={(row) => row.evaluation_question_id}
              emptyTitle={t("noQuestions")}
              filters={[
                {
                  id: "show",
                  label: t("result"),
                  value: show,
                  onChange: (value) => write({ show: value, page: null }),
                  options: CHANGES.map((value) => ({
                    value,
                    label: t(`verdicts.${value}`),
                  })),
                },
              ]}
              columns={[
                {
                  id: "question",
                  header: t("question"),
                  cell: (row) => <bdi>{row.question}</bdi>,
                },
                {
                  id: "change",
                  header: t("result"),
                  cell: (row) => {
                    const change = changeOf(row);
                    return (
                      <StateText
                        tone={change === "worse" ? "danger" : "neutral"}
                        label={t(`verdicts.${change}`)}
                      />
                    );
                  },
                },
                {
                  id: "before",
                  header: t("before"),
                  align: "end",
                  cell: (row) => outcome(row.run_a),
                },
                {
                  id: "after",
                  header: t("after"),
                  align: "end",
                  cell: (row) => outcome(row.run_b),
                },
              ]}
            />
          </Section>
          <MetricChanges changes={changesOf(report)} />
        </div>
      ) : null}
    </SectionState>
  );
}
