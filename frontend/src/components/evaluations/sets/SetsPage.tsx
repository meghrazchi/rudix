"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { useScheduleText } from "@/components/evaluations/schedules/use-schedule-text";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { CheckQualityButton } from "@/components/evaluations/shared/CheckQualityButton";
import { LastChecked } from "@/components/evaluations/shared/LastChecked";
import { PagedTable } from "@/components/evaluations/shared/PagedTable";
import type { SetResult } from "@/components/evaluations/shared/recent-results";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { useRecentResults } from "@/components/evaluations/shared/use-recent-results";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import {
  Change,
  RunState,
  useScoreText,
} from "@/components/evaluations/shared/words";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import type { TableColumn } from "@/components/ui/table/types";
import { listSchedules } from "@/lib/api/evaluation-runs";
import type { EvaluationSetResponse } from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import { useFeatureFlags } from "@/lib/use-feature-flags";

const SetFormDialog = dynamic(
  () =>
    import("@/components/evaluations/sets/SetFormDialog").then(
      (module) => module.SetFormDialog,
    ),
  { ssr: false },
);

/** Earlier releases kept the runs in the browser, for everyone who used it. */
const OLD_HISTORY_KEY = "rudix.evaluations.run-history.v1";
const setHref = (id: string) => `/evaluations/sets/${id}`;

type Row = {
  set: EvaluationSetResponse;
  result: SetResult | undefined;
  schedule: string | null;
};

/** Every question set with how it did the last time it was checked. */
export function SetsPage() {
  const t = useTranslations("evaluations.sets");
  const router = useRouter();
  const { canManage } = useEvaluationAccess();
  const { read, write } = useUrlState();
  const [search, setSearch] = useState(read("q") ?? "");
  const [creating, setCreating] = useState(false);
  const scoreText = useScoreText();
  const scheduleText = useScheduleText();
  const sets = useQuestionSets();
  const recent = useRecentResults();
  const { results } = recent;
  // While schedules are off nothing runs on its own, so none is shown.
  const planned = useFeatureFlags().flags.evaluation_schedules === true;
  const schedules = useQuery({
    queryKey: queryKeys.evaluations.schedules(),
    queryFn: () => listSchedules(),
    enabled: planned,
  });

  useEffect(() => window.localStorage.removeItem(OLD_HISTORY_KEY), []);

  const rows = useMemo<Row[]>(() => {
    const words = search.trim().toLowerCase();
    return (sets.data?.items ?? [])
      .filter((set) =>
        `${set.name} ${set.description ?? ""}`.toLowerCase().includes(words),
      )
      .map((set) => {
        const plan = schedules.data?.items.find(
          (item) =>
            item.enabled && item.evaluation_set_id === set.evaluation_set_id,
        );
        return {
          set,
          result: results.get(set.evaluation_set_id),
          schedule: plan ? scheduleText(plan) : null,
        };
      });
  }, [results, scheduleText, schedules.data, search, sets.data]);

  const columns: TableColumn<Row>[] = [
    {
      id: "name",
      header: t("name"),
      sortValue: (row) => row.set.name,
      cell: ({ set }) => (
        <Link
          href={setHref(set.evaluation_set_id)}
          className="app-focus rounded hover:underline"
        >
          <bdi>{set.name}</bdi>
        </Link>
      ),
    },
    {
      id: "questions",
      header: t("questions"),
      align: "end",
      sortValue: (row) => row.set.question_count,
      cell: (row) => row.set.question_count,
    },
    {
      id: "result",
      header: t("lastResult"),
      align: "end",
      sortValue: (row) => row.result?.score ?? null,
      cell: ({ result }) => {
        if (!result?.last) return "-";
        return result.score === null ? (
          <RunState status={result.last.status} outcome={result.last.outcome} />
        ) : (
          scoreText(result.score)
        );
      },
    },
    {
      id: "change",
      header: t("change"),
      sortValue: (row) => row.result?.change ?? null,
      cell: (row) => <Change value={row.result?.change ?? null} />,
    },
    {
      id: "checked",
      header: t("lastChecked"),
      sortValue: (row) => row.result?.last?.created_at ?? null,
      cell: (row) => (
        <LastChecked setId={row.set.evaluation_set_id} recent={recent} />
      ),
    },
  ];
  if (planned) {
    columns.push({
      id: "schedule",
      header: t("schedule"),
      hideOnPhone: true,
      cell: (row) => row.schedule ?? "-",
    });
  }

  const newSet = canManage ? (
    <Button onClick={() => setCreating(true)}>{t("newSet")}</Button>
  ) : null;

  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      actions={<CheckQualityButton />}
      overlay={
        creating ? (
          <SetFormDialog
            onClose={() => setCreating(false)}
            onSaved={(setId) => router.push(setHref(setId))}
          />
        ) : null
      }
    >
      <PagedTable
        label={t("title")}
        columns={columns}
        rows={rows}
        rowId={(row) => row.set.evaluation_set_id}
        search={{
          value: search,
          placeholder: t("search"),
          onChange: (value) => {
            setSearch(value);
            write({ q: value, page: null });
          },
        }}
        toolbarActions={newSet}
        isLoading={sets.isLoading}
        error={sets.error}
        onRetry={() => void sets.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={canManage ? t("emptyHint") : undefined}
      />
    </ListTemplate>
  );
}
