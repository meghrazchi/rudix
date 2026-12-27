"use client";

import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { StateText, type StateTone } from "@/components/admin/kit/StateText";
import {
  QUESTION_STATES,
  rowOfItem,
  rowOfResult,
  worstFirst,
  type QuestionRow,
  type QuestionState,
} from "@/components/evaluations/run/question-row";
import { useSecondsText } from "@/components/evaluations/shared/metrics";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import { useScoreText } from "@/components/evaluations/shared/words";
import type { TableColumn, TableFilter } from "@/components/ui/table/types";
import {
  getRun,
  listRunItems,
  type ItemFilters,
  type RunDetail,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { isActiveRun } from "@/lib/evaluations/run-format";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const QuestionPanel = dynamic(
  () =>
    import("@/components/evaluations/run/QuestionPanel").then(
      (module) => module.QuestionPanel,
    ),
  { ssr: false },
);

const TONE: Partial<Record<QuestionState, StateTone>> = {
  error: "danger",
  failed: "danger",
};
const PAGE = 100;

type Page = { rows: QuestionRow[]; next: string | null; total?: number };

/** Runs of the newer engine: items, with filters of the server. */
async function loadItems(
  runId: string,
  filters: ItemFilters,
  cursor: string,
): Promise<Page> {
  const page = await listRunItems(runId, {
    ...filters,
    ...(cursor ? { cursor } : {}),
    limit: PAGE,
  });
  return {
    rows: page.items.map(rowOfItem),
    next: page.next_cursor ?? null,
  };
}

/** Runs of the earlier engine keep their results in the run itself. */
async function loadResults(runId: string, offset: number): Promise<Page> {
  const { results } = await getRun(runId, { limit: PAGE, offset });
  const end = offset + results.items.length;
  return {
    rows: results.items.map(rowOfResult),
    next: end < results.total ? String(end) : null,
    total: results.total,
  };
}

/** The questions of a check, the ones that went wrong on top. */
export function RunQuestions({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runQuestions");
  const scoreText = useScoreText();
  const seconds = useSecondsText();
  const { read, write } = useUrlState();
  const [search, setSearch] = useState(read("q") ?? "");
  const [openId, setOpenId] = useState<string | null>(null);
  const newer = run.engine === "v2";
  const runId = run.evaluation_run_id;
  const show = QUESTION_STATES.find((state) => state === read("show")) ?? null;
  const changed = read("changed");
  const tag = useDebouncedValue(newer ? search.trim() : "", 300);
  const filters: ItemFilters = newer
    ? {
        ...(changed === "regressed" || changed === "fixed" ? { changed } : {}),
        ...(tag ? { tag } : {}),
      }
    : {};
  // The changed filter computes a comparison and is limited: never polled.
  const polls = isActiveRun(run.status) && !filters.changed;
  const interval = useRealtimeAwareInterval(
    (query: { state: { status: string } }) =>
      polls && query.state.status !== "error" ? 5_000 : false,
    { covered: false },
  );
  const query = useInfiniteQuery({
    queryKey: queryKeys.evaluations.run(runId, {
      view: "questions",
      ...filters,
    }),
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      newer
        ? loadItems(runId, filters, pageParam)
        : loadResults(runId, Number(pageParam)),
    getNextPageParam: (page) => page.next,
    refetchInterval: interval,
  });
  const loaded = query.data?.pages.flatMap((page) => page.rows) ?? [];
  const words = newer ? "" : search.trim().toLowerCase();
  const rows = worstFirst(
    loaded.filter(
      (row) =>
        (!show || row.state === show) &&
        row.question.toLowerCase().includes(words),
    ),
  );
  const opened = loaded.find((row) => row.id === openId);
  const present = QUESTION_STATES.filter((state) =>
    loaded.some((row) => row.state === state),
  );

  const columns: TableColumn<QuestionRow>[] = [
    {
      id: "question",
      header: t("question"),
      cell: (row) => <bdi className="line-clamp-3">{row.question}</bdi>,
    },
    {
      id: "state",
      header: t("state"),
      cell: (row) => (
        <StateText
          tone={TONE[row.state] ?? "neutral"}
          label={t(`states.${row.state}`)}
        />
      ),
    },
    {
      id: "score",
      header: t("score"),
      align: "end",
      cell: (row) => scoreText(row.score),
    },
    {
      id: "time",
      header: t("time"),
      align: "end",
      hideOnPhone: true,
      cell: (row) => seconds(row.durationMs),
    },
  ];
  const tableFilters: TableFilter[] = [
    {
      id: "show",
      label: t("state"),
      value: show,
      onChange: (value) => write({ show: value }),
      options: (show && !present.includes(show)
        ? [...present, show]
        : present
      ).map((state) => ({ value: state, label: t(`states.${state}`) })),
    },
  ];
  if (newer && run.status === "completed") {
    tableFilters.push({
      id: "changed",
      label: t("changed"),
      value: filters.changed ?? null,
      onChange: (value) => write({ changed: value }),
      options: [
        { value: "regressed", label: t("worse") },
        { value: "fixed", label: t("better") },
      ],
    });
  }

  return (
    <>
      <PlainTable
        label={t("title")}
        columns={columns}
        rows={rows}
        rowId={(row) => row.id}
        onRowOpen={(row) => setOpenId(row.id)}
        search={{
          value: search,
          placeholder: newer ? t("searchTag") : t("search"),
          onChange: (value) => {
            setSearch(value);
            write({ q: value });
          },
        }}
        filters={tableFilters}
        paging={{
          kind: "more",
          shown: loaded.length,
          total: query.data?.pages[0].total,
          hasMore: query.hasNextPage,
          isLoadingMore: query.isFetchingNextPage,
          onLoadMore: () => void query.fetchNextPage(),
        }}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
      />
      {query.hasNextPage ? (
        <p className="text-app-ink-subtle mt-2 text-sm">{t("loadedFirst")}</p>
      ) : null}
      {opened ? (
        <QuestionPanel
          runId={runId}
          row={opened}
          reviewable={
            !isActiveRun(run.status) && opened.item?.status === "scored"
          }
          onClose={() => setOpenId(null)}
        />
      ) : null}
    </>
  );
}
