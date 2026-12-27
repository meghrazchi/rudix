"use client";

import { useState } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useMetricName } from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useScoreText } from "@/components/evaluations/shared/words";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import {
  deleteCalibrationExample,
  getCalibration,
  listCalibrationExamples,
  startCalibration,
  type CalibrationExample,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { record } from "@/lib/evaluations/run-format";

const ExampleDrawer = dynamic(
  () =>
    import("@/components/evaluations/calibration/ExampleDrawer").then(
      (module) => module.ExampleDrawer,
    ),
  { ssr: false },
);

/** Does the AI judge agree with people? Examples scored by hand tell. */
export function CalibrationPage() {
  const t = useTranslations("evaluations.calibration");
  const client = useQueryClient();
  const errorText = useErrorText();
  const scoreText = useScoreText();
  const metricName = useMetricName();
  const { canManage } = useEvaluationAccess();
  const [adding, setAdding] = useState(false);
  const [doomed, setDoomed] = useState<CalibrationExample | null>(null);
  const status = useQuery({
    queryKey: queryKeys.evaluations.calibration("status"),
    queryFn: getCalibration,
  });
  const examples = useInfiniteQuery({
    queryKey: queryKeys.evaluations.calibration("examples"),
    initialPageParam: "",
    queryFn: ({ pageParam }) => listCalibrationExamples(pageParam || undefined),
    getNextPageParam: (page) => page.next_after_id ?? null,
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["evaluations", "calibration"] });
  const start = useMutation({
    mutationFn: startCalibration,
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (example: CalibrationExample) =>
      deleteCalibrationExample(example.example_id),
    onSuccess: async () => {
      await refresh();
      setDoomed(null);
    },
  });
  const state = status.data;
  const rows = examples.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      back={{ href: "/evaluations/runs", label: t("back") }}
      actions={
        canManage ? (
          <Button
            variant="primary"
            loading={start.isPending}
            onClick={() => start.mutate()}
          >
            {t("run")}
          </Button>
        ) : null
      }
      summary={
        <>
          {start.error ? (
            <Notice tone="danger">{errorText(start.error)}</Notice>
          ) : null}
          {start.isSuccess ? (
            <Notice tone="success">{t("started")}</Notice>
          ) : null}
          <SectionState
            isLoading={status.isLoading}
            error={status.error}
            onRetry={() => void status.refetch()}
          >
            {state ? (
              <Facts
                columns={3}
                items={[
                  {
                    label: t("trust"),
                    value: state.verified ? (
                      t("verified")
                    ) : (
                      <StateText tone="warning" label={t("unverified")} />
                    ),
                  },
                  ...Object.entries(state.metrics ?? {}).map(
                    ([name, value]) => ({
                      label: t("agreement", { name: metricName(name) }),
                      value: t("agreementOf", {
                        rate: scoreText(record(value).agreement_rate),
                        count: Number(record(value).n ?? 0),
                      }),
                    }),
                  ),
                  {
                    label: t("lastRun"),
                    value: state.stale ? (
                      <StateText tone="warning" label={t("stale")} />
                    ) : (
                      <When value={state.computed_at} empty={t("never")} />
                    ),
                  },
                  { label: t("model"), value: state.judge.model },
                  ...(state.judge_errors
                    ? [{ label: t("errors"), value: state.judge_errors }]
                    : []),
                ]}
              />
            ) : null}
          </SectionState>
        </>
      }
      overlay={
        <>
          {adding ? <ExampleDrawer onClose={() => setAdding(false)} /> : null}
          {doomed ? (
            <ConfirmDialog
              open
              title={t("deleteTitle")}
              description={<bdi>{doomed.question}</bdi>}
              confirmLabel={t("delete")}
              pending={remove.isPending}
              error={errorText(remove.error)}
              onClose={() => setDoomed(null)}
              onConfirm={() => remove.mutate(doomed)}
            />
          ) : null}
        </>
      }
    >
      <Section
        title={t("examples")}
        description={t("examplesHint")}
        actions={
          canManage ? (
            <Button onClick={() => setAdding(true)}>{t("add")}</Button>
          ) : null
        }
      >
        <AdminTable<CalibrationExample>
          label={t("examples")}
          columnChoice={false}
          rows={rows}
          rowId={(row) => row.example_id}
          rowLabel={(row) => row.question}
          rowActions={
            canManage
              ? (example) => [
                  {
                    label: t("delete"),
                    danger: true,
                    onSelect: () => {
                      remove.reset();
                      setDoomed(example);
                    },
                  },
                ]
              : undefined
          }
          isLoading={examples.isLoading}
          error={examples.error}
          onRetry={() => void examples.refetch()}
          emptyTitle={t("empty")}
          paging={
            examples.hasNextPage
              ? {
                  kind: "more",
                  shown: rows.length,
                  hasMore: true,
                  isLoadingMore: examples.isFetchingNextPage,
                  onLoadMore: () => void examples.fetchNextPage(),
                }
              : undefined
          }
          columns={[
            {
              id: "question",
              header: t("question"),
              cell: (row) => <bdi className="line-clamp-3">{row.question}</bdi>,
            },
            {
              id: "answer",
              header: t("answer"),
              cell: (row) => <bdi className="line-clamp-3">{row.answer}</bdi>,
            },
            {
              id: "scores",
              header: t("scores"),
              cell: (row) =>
                Object.entries(row.human_scores)
                  .map(
                    ([name, value]) =>
                      `${metricName(name)}: ${scoreText(value)}`,
                  )
                  .join(", "),
            },
          ]}
        />
      </Section>
    </ListTemplate>
  );
}
