"use client";

import { useState } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { useScheduleText } from "@/components/evaluations/schedules/use-schedule-text";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { useQuestionSets } from "@/components/evaluations/shared/use-question-sets";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import {
  deleteSchedule,
  listSchedules,
  updateSchedule,
  type Schedule,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { useFeatureFlags } from "@/lib/use-feature-flags";

const ScheduleDialog = dynamic(
  () =>
    import("@/components/evaluations/schedules/ScheduleDialog").then(
      (module) => module.ScheduleDialog,
    ),
  { ssr: false },
);

type Open =
  | { kind: "edit"; schedule?: Schedule }
  | { kind: "delete"; schedule: Schedule };

/**
 * Checks that run on their own. While the feature is off, existing schedules
 * can only be paused or deleted: that is all the server accepts.
 */
export function SchedulesPage() {
  const t = useTranslations("evaluations.schedules");
  const client = useQueryClient();
  const errorText = useErrorText();
  const scheduleText = useScheduleText();
  const { canManage } = useEvaluationAccess();
  const { flags, isLoading: flagsLoading } = useFeatureFlags();
  const enabled = flags.evaluation_schedules === true;
  const [open, setOpen] = useState<Open | null>(null);
  const sets = useQuestionSets();
  const schedules = useInfiniteQuery({
    queryKey: queryKeys.evaluations.schedules({ view: "all" }),
    initialPageParam: "",
    queryFn: ({ pageParam }) => listSchedules(pageParam || undefined),
    getNextPageParam: (page) => page.next_after_id ?? null,
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["evaluations", "schedules"] });
  const toggle = useMutation({
    mutationFn: (schedule: Schedule) =>
      updateSchedule(schedule.schedule_id, { enabled: !schedule.enabled }),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (schedule: Schedule) => deleteSchedule(schedule.schedule_id),
    onSuccess: async () => {
      await refresh();
      setOpen(null);
    },
  });
  const rows = schedules.data?.pages.flatMap((page) => page.items) ?? [];
  const names = new Map(
    sets.data?.items.map((set) => [set.evaluation_set_id, set.name]),
  );
  const add =
    canManage && enabled ? (
      <Button variant="primary" onClick={() => setOpen({ kind: "edit" })}>
        {t("new")}
      </Button>
    ) : null;

  return (
    <ListTemplate
      title={t("title")}
      description={t("description")}
      actions={add}
      summary={
        <>
          {!flagsLoading && !enabled ? (
            <Notice tone="info">{t("off")}</Notice>
          ) : null}
          {toggle.error ? (
            <Notice tone="danger">{errorText(toggle.error)}</Notice>
          ) : null}
        </>
      }
      overlay={
        <>
          {open?.kind === "edit" ? (
            <ScheduleDialog
              schedule={open.schedule}
              onClose={() => setOpen(null)}
            />
          ) : null}
          {open?.kind === "delete" ? (
            <ConfirmDialog
              open
              title={t("deleteTitle", { name: open.schedule.name })}
              description={t("deleteHint")}
              confirmLabel={t("delete")}
              pending={remove.isPending}
              error={errorText(remove.error)}
              onClose={() => setOpen(null)}
              onConfirm={() => remove.mutate(open.schedule)}
            />
          ) : null}
        </>
      }
    >
      <AdminTable<Schedule>
        label={t("title")}
        columnChoice={false}
        rows={rows}
        rowId={(row) => row.schedule_id}
        rowLabel={(row) => row.name}
        onRowOpen={
          canManage && enabled
            ? (schedule) => setOpen({ kind: "edit", schedule })
            : undefined
        }
        rowActions={
          canManage
            ? (schedule) => [
                ...(schedule.enabled || enabled
                  ? [
                      {
                        label: schedule.enabled ? t("pause") : t("resume"),
                        disabled: toggle.isPending,
                        onSelect: () => toggle.mutate(schedule),
                      },
                    ]
                  : []),
                {
                  label: t("delete"),
                  danger: true,
                  onSelect: () => {
                    remove.reset();
                    setOpen({ kind: "delete", schedule });
                  },
                },
              ]
            : undefined
        }
        isLoading={schedules.isLoading}
        error={schedules.error}
        onRetry={() => void schedules.refetch()}
        emptyTitle={t("emptyTitle")}
        emptyDescription={add ? t("emptyHint") : undefined}
        paging={
          schedules.hasNextPage
            ? {
                kind: "more",
                shown: rows.length,
                hasMore: true,
                isLoadingMore: schedules.isFetchingNextPage,
                onLoadMore: () => void schedules.fetchNextPage(),
              }
            : undefined
        }
        columns={[
          {
            id: "name",
            header: t("name"),
            cell: (row) => <bdi>{row.name}</bdi>,
          },
          {
            id: "set",
            header: t("set"),
            cell: (row) => (
              <Link
                href={`/evaluations/sets/${row.evaluation_set_id}`}
                className="app-focus rounded hover:underline"
              >
                <bdi>{names.get(row.evaluation_set_id) ?? t("openSet")}</bdi>
              </Link>
            ),
          },
          {
            id: "often",
            header: t("howOften"),
            cell: (row) => (
              <span title={row.timezone}>{scheduleText(row)}</span>
            ),
          },
          {
            id: "next",
            header: t("next"),
            cell: (row) =>
              row.enabled ? <When value={row.next_run_at} /> : t("paused"),
          },
          {
            id: "last",
            header: t("last"),
            cell: (row) => {
              if (row.last_error_code) {
                return <StateText tone="danger" label={t("lastFailed")} />;
              }
              const when = <When value={row.last_run_at} empty={t("never")} />;
              return row.last_run_id ? (
                <Link
                  href={`/evaluations/runs/${row.last_run_id}`}
                  className="app-focus rounded hover:underline"
                >
                  {when}
                </Link>
              ) : (
                when
              );
            },
          },
        ]}
      />
    </ListTemplate>
  );
}
