"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { wordFor } from "@/components/admin/kit/words";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { RUN_STATUSES } from "@/components/evaluations/shared/words";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import {
  finalizeExperimentRun,
  listExperimentRuns,
  type VariantRunSummary,
} from "@/lib/api/ab-testing";
import { queryKeys } from "@/lib/api/query";

/** The latest run of a test. Values appear once a check has measured them. */
export function TestResult({ testId }: { testId: string }) {
  const t = useTranslations("evaluations.abTest");
  const status = useTranslations("evaluations.status");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const errorText = useErrorText();
  const client = useQueryClient();
  const { canManage } = useEvaluationAccess();
  const runs = useQuery({
    queryKey: queryKeys.evaluations.abTests({ testId, view: "runs" }),
    queryFn: () => listExperimentRuns(testId, { limit: 1 }),
  });
  const finish = useMutation({
    mutationFn: (runId: string) => finalizeExperimentRun(testId, runId),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: ["evaluations", "ab-tests"] }),
  });
  const latest = runs.data?.items[0];
  const summaries = latest?.variant_summaries ?? [];
  const metrics = [
    ...new Set(
      summaries.flatMap((row) =>
        Object.entries(row.metrics_summary)
          .filter(([, value]) => typeof value === "number")
          .map(([name]) => name),
      ),
    ),
  ];
  const nothingStarted =
    latest?.status === "running" &&
    summaries.every((row) => !row.evaluation_run_id);

  return (
    <Section
      title={t("result")}
      description={latest ? t("resultHint") : undefined}
      actions={
        canManage && latest?.status === "running" ? (
          <Button
            loading={finish.isPending}
            onClick={() => finish.mutate(latest.experiment_run_id)}
          >
            {t("finish")}
          </Button>
        ) : null
      }
    >
      {finish.error ? (
        <div className="mb-3">
          <Notice tone="danger">{errorText(finish.error)}</Notice>
        </div>
      ) : null}
      {nothingStarted ? (
        <div className="mb-3">
          <Notice tone="warning">{t("nothingStarted")}</Notice>
        </div>
      ) : null}
      <SectionState
        isLoading={runs.isLoading}
        error={runs.error}
        onRetry={() => void runs.refetch()}
        isEmpty={summaries.length === 0}
        emptyTitle={t("noResult")}
        emptyDescription={t("noResultHint")}
      >
        <PlainTable<VariantRunSummary>
          label={t("result")}
          rows={summaries}
          rowId={(row) => row.variant_id}
          columns={[
            {
              id: "variant",
              header: t("variant"),
              cell: (row) => <bdi>{row.variant_label}</bdi>,
            },
            {
              id: "state",
              header: t("state"),
              cell: (row) =>
                row.error_detail ? (
                  <StateText tone="danger" label={row.error_detail} />
                ) : (
                  wordFor(RUN_STATUSES, row.status, (known) => status(known))
                ),
            },
            ...metrics.map((metric) => ({
              id: metric,
              header: metricName(metric),
              align: "end" as const,
              cell: (row: VariantRunSummary) => {
                const delta = row.deltas_vs_reference?.find(
                  (item) => item.metric === metric,
                );
                const value = metricValue(metric, row.metrics_summary[metric]);
                return delta?.improved === true ? (
                  <span className="text-app-success">
                    {t("betterThan", { value })}
                  </span>
                ) : delta?.improved === false && delta.delta ? (
                  <span className="text-app-danger">
                    {t("worseThan", { value })}
                  </span>
                ) : (
                  value
                );
              },
            })),
            {
              id: "check",
              header: t("check"),
              cell: (row) =>
                row.evaluation_run_id ? (
                  <Link
                    href={`/evaluations/runs/${row.evaluation_run_id}`}
                    className="app-focus text-app-accent rounded hover:underline"
                  >
                    {t("openCheck")}
                  </Link>
                ) : (
                  "-"
                ),
            },
          ]}
        />
      </SectionState>
    </Section>
  );
}
