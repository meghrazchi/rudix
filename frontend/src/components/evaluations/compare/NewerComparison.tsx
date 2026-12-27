"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import {
  MetricChanges,
  type MetricChange,
} from "@/components/evaluations/compare/MetricChanges";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getComparison,
  listChangedItems,
  type Comparison,
  type ComparisonItemList,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";

type Changed = ComparisonItemList["items"][number];

function changesOf(report: Comparison): MetricChange[] {
  return Object.entries(report.metrics).map(([metric, block]) => ({
    metric,
    before: block.reference ?? null,
    after: block.candidate ?? null,
    difference: block.difference,
    range: block.ci,
    verdict: !report.comparable
      ? "unclear"
      : block.regression
        ? "worse"
        : block.improvement
          ? "better"
          : block.not_comparable_reason
            ? "otherJudge"
            : block.insufficient_data
              ? "tooFew"
              : "same",
  }));
}

/** Two checks of the newer engine: tested differences and changed answers. */
export function NewerComparison({
  runId,
  referenceRunId,
  targetIndex,
}: {
  runId: string;
  referenceRunId: string;
  targetIndex: number;
}) {
  const t = useTranslations("evaluations.compare");
  const params = {
    reference_run_id: referenceRunId,
    target_index: targetIndex,
  };
  const comparison = useQuery({
    queryKey: queryKeys.evaluations.compare(runId, referenceRunId, params),
    queryFn: () => getComparison(runId, params),
  });
  const report = comparison.data;
  const differences = report?.fingerprint_differences ?? [];
  return (
    <SectionState
      isLoading={comparison.isLoading}
      error={comparison.error}
      onRetry={() => void comparison.refetch()}
    >
      {report ? (
        <div className="space-y-8">
          {report.comparable ? null : (
            <Notice tone="warning">{t("notComparable")}</Notice>
          )}
          <ChangedQuestions
            runId={runId}
            referenceRunId={referenceRunId}
            targetIndex={targetIndex}
          />
          <MetricChanges changes={changesOf(report)} />
          {differences.length ? (
            <LazyDisclosure
              label={t("settingsDiffer", { count: differences.length })}
            >
              <PlainTable
                label={t("settings")}
                rows={differences}
                rowId={(row) => row.field}
                columns={[
                  {
                    id: "field",
                    header: t("setting"),
                    cell: (row) => row.field.replaceAll("_", " "),
                  },
                  {
                    id: "before",
                    header: t("before"),
                    cell: (row) => String(row.reference ?? "-"),
                  },
                  {
                    id: "after",
                    header: t("after"),
                    cell: (row) => String(row.candidate ?? "-"),
                  },
                ]}
              />
            </LazyDisclosure>
          ) : null}
        </div>
      ) : null}
    </SectionState>
  );
}

/** The questions that went from right to wrong, or back, with both answers. */
function ChangedQuestions({
  runId,
  referenceRunId,
  targetIndex,
}: {
  runId: string;
  referenceRunId: string;
  targetIndex: number;
}) {
  const t = useTranslations("evaluations.compare");
  const { read, write } = useUrlState();
  // Worse ones first: they are what a person has to look at.
  const show = read("show") === "fixed" ? "fixed" : "regressed";
  const params = {
    reference_run_id: referenceRunId,
    target_index: targetIndex,
    change: show,
    limit: 20,
  } as const;
  const query = useInfiniteQuery({
    queryKey: queryKeys.evaluations.compare(runId, referenceRunId, params),
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      listChangedItems(
        runId,
        pageParam ? { ...params, after_question_id: pageParam } : params,
      ),
    getNextPageParam: (page) => page.next_after_question_id ?? null,
  });
  const rows = query.data?.pages.flatMap((page) => page.items) ?? [];
  const answer = (value: string | null | undefined, restricted: boolean) =>
    restricted ? (
      <span className="text-app-ink-subtle">{t("restricted")}</span>
    ) : (
      <span dir="auto">{value || t("noAnswer")}</span>
    );
  return (
    <Section title={t("changed")} description={t("changedHint")}>
      <PlainTable<Changed>
        label={t("changed")}
        toolbarActions={
          <Select
            aria-label={t("result")}
            className="w-auto"
            value={show}
            onChange={(event) => write({ show: event.target.value })}
          >
            <option value="regressed">{t("verdicts.worse")}</option>
            <option value="fixed">{t("verdicts.better")}</option>
          </Select>
        }
        rows={rows}
        rowId={(row) => row.question_id}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={show === "fixed" ? t("noneBetter") : t("noneWorse")}
        paging={{
          kind: "more",
          shown: rows.length,
          hasMore: query.hasNextPage,
          isLoadingMore: query.isFetchingNextPage,
          onLoadMore: () => void query.fetchNextPage(),
        }}
        columns={[
          {
            id: "question",
            header: t("question"),
            cell: (row) => <bdi>{row.question ?? "-"}</bdi>,
          },
          {
            id: "change",
            header: t("result"),
            cell: (row) =>
              row.change === "regressed" ? (
                <StateText tone="danger" label={t("verdicts.worse")} />
              ) : (
                t("verdicts.better")
              ),
          },
          {
            id: "before",
            header: t("answerBefore"),
            cell: (row) =>
              answer(row.reference_answer, row.reference_answer_restricted),
          },
          {
            id: "after",
            header: t("answerAfter"),
            cell: (row) =>
              answer(row.candidate_answer, row.candidate_answer_restricted),
          },
        ]}
      />
    </Section>
  );
}
