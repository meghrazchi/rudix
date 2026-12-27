"use client";

import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { useCountsText } from "@/components/automations/results/use-counts-text";
import {
  useAutomationList,
  useAutomationResults,
} from "@/components/automations/shared/use-automations";
import { useMomentText } from "@/components/automations/shared/use-schedule-text";
import { useUrlState } from "@/components/evaluations/shared/use-url-state";
import type {
  Automation,
  AutomationResultSummary,
} from "@/lib/api/automations";

// Without a menu per row nobody reads a label of a row.
const idOf = (row: AutomationResultSummary) => row.id;

/** The next planned result, to say when an empty list will have one. */
function nextRun(automations: readonly Automation[]): string | undefined {
  return automations
    .filter(
      (row) => row.status === "active" && row.schedule.kind !== "on_change",
    )
    .flatMap((row) => row.next_run_at ?? [])
    .sort()[0];
}

/** Everything the automations found, newest first. */
export function ResultsTab({ onOpen }: { onOpen: (resultId: string) => void }) {
  const t = useTranslations("automations.results");
  const countsText = useCountsText();
  const moment = useMomentText();
  const { read, write } = useUrlState();
  const unread = read("show") === "unread";
  const automations = useAutomationList();
  const results = useAutomationResults({ unread });
  const own = automations.data?.items ?? [];

  const next = nextRun(own);
  const hint = own.some((row) => row.status === "active")
    ? next
      ? t("emptyNext", { when: moment(next) })
      : t("emptyAny")
    : own.length > 0
      ? t("emptyPaused")
      : undefined;
  return (
    <AdminTable<AutomationResultSummary>
      label={t("result")}
      columnChoice={false}
      rows={results.rows}
      rowId={idOf}
      rowLabel={idOf}
      onRowOpen={(row) => onOpen(row.id)}
      filters={[
        {
          id: "show",
          label: t("filter"),
          value: unread ? "unread" : null,
          options: [{ value: "unread", label: t("filterUnread") }],
          onChange: (value) => write({ show: value }),
        },
      ]}
      isLoading={results.isLoading}
      error={results.error}
      onRetry={() => void results.refetch()}
      emptyTitle={t("emptyTitle")}
      emptyDescription={hint}
      paging={
        results.hasNextPage
          ? {
              kind: "more",
              shown: results.rows.length,
              hasMore: true,
              isLoadingMore: results.isFetchingNextPage,
              onLoadMore: () => void results.fetchNextPage(),
            }
          : undefined
      }
      columns={[
        {
          id: "name",
          header: t("name"),
          cell: (row) => (
            <span className="inline-flex items-center gap-2">
              <bdi className={row.read ? undefined : "font-semibold"}>
                {row.automation.name}
              </bdi>
              {row.read ? null : (
                <span className="bg-app-accent-soft text-app-accent rounded px-1.5 py-0.5 text-xs font-medium">
                  {t("unread")}
                </span>
              )}
            </span>
          ),
        },
        { id: "result", header: t("result"), cell: countsText },
        {
          id: "when",
          header: t("when"),
          cell: (row) => (
            <>
              <When value={row.created_at} />
              {row.late ? ` (${t("late")})` : null}
            </>
          ),
        },
      ]}
    />
  );
}
