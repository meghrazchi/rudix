"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  deleteSchedule,
  listSchedules,
  updateSchedule,
  type Schedule,
} from "@/lib/api/evaluation-runs";
import { listEvaluationSets } from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import { shortId } from "@/lib/evaluations/run-format";

import { ScheduleForm } from "./ScheduleForm";
import {
  ActionError,
  buttonClass,
  Cell,
  ConfirmDelete,
  DataTable,
  linkClass,
  Page,
  QueryGate,
  Row,
  useCanManage,
} from "./ui";

const when = (value: string | null | undefined) =>
  value ? new Date(value).toLocaleString() : "-";

export function SchedulesPage() {
  const t = useTranslations("evaluations.runCenter.schedules");
  const root = useTranslations("evaluations.runCenter");
  const client = useQueryClient();
  const canManage = useCanManage();
  const [after, setAfter] = useState<string[]>([]);
  const [editing, setEditing] = useState<Schedule | null>(null);
  const schedules = useQuery({
    queryKey: ["evaluations", "schedules", after.at(-1) ?? ""],
    queryFn: () => listSchedules(after.at(-1)),
  });
  const sets = useQuery({
    queryKey: queryKeys.evaluations.sets,
    queryFn: () => listEvaluationSets({ limit: 100, offset: 0 }),
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["evaluations", "schedules"] });
  const toggle = useMutation({
    mutationFn: (item: Schedule) =>
      updateSchedule(item.schedule_id, { enabled: !item.enabled }),
    onSuccess: refresh,
  });
  const [doomed, setDoomed] = useState<Schedule | null>(null);
  const remove = useMutation({
    mutationFn: deleteSchedule,
    onSuccess: refresh,
    onSettled: () => setDoomed(null),
  });
  const items = schedules.data?.items ?? [];
  const names = new Map(
    sets.data?.items.map((item) => [item.evaluation_set_id, item.name]),
  );

  return (
    <Page title={t("title")}>
      <ActionError error={toggle.error ?? remove.error} />
      {canManage ? (
        <ScheduleForm
          key={editing?.schedule_id ?? "new"}
          schedule={editing}
          datasets={sets.data?.items ?? []}
          onDone={() => {
            setEditing(null);
            void refresh();
          }}
        />
      ) : null}
      <QueryGate
        query={schedules}
        empty={items.length === 0}
        emptyTitle={t("empty")}
      >
        <DataTable
          caption={t("title")}
          headers={[
            t("name"),
            t("dataset"),
            t("cron"),
            t("next"),
            t("last"),
            t("state"),
            t("actions"),
          ]}
        >
          {items.map((item) => (
            <Row key={item.schedule_id}>
              <Cell>
                <bdi>{item.name}</bdi>
              </Cell>
              <Cell>
                <bdi>
                  {names.get(item.evaluation_set_id) ??
                    shortId(item.evaluation_set_id)}
                </bdi>
              </Cell>
              <Cell>
                <code dir="ltr">{item.cron}</code> {item.timezone}
              </Cell>
              <Cell>{when(item.next_run_at)}</Cell>
              <Cell>
                {item.last_run_id ? (
                  <Link
                    className={linkClass}
                    href={`/evaluations/runs/${item.last_run_id}`}
                  >
                    {when(item.last_run_at)}
                  </Link>
                ) : (
                  when(item.last_run_at)
                )}
              </Cell>
              <Cell>
                {item.enabled ? t("enabled") : t("disabled")}
                {item.disabled_reason ? (
                  <code className="block">{item.disabled_reason}</code>
                ) : null}
                {item.last_error_code ? (
                  <code className="block">{item.last_error_code}</code>
                ) : null}
              </Cell>
              <Cell>
                {canManage ? (
                  <span className="flex flex-wrap gap-1">
                    <button
                      type="button"
                      className={buttonClass}
                      onClick={() => setEditing(item)}
                    >
                      {t("edit")}
                    </button>
                    <button
                      type="button"
                      className={buttonClass}
                      disabled={toggle.isPending}
                      onClick={() => toggle.mutate(item)}
                    >
                      {item.enabled ? t("disable") : t("enable")}
                    </button>
                    <button
                      type="button"
                      className={buttonClass}
                      disabled={remove.isPending}
                      onClick={() => setDoomed(item)}
                    >
                      {t("delete")}
                    </button>
                  </span>
                ) : null}
              </Cell>
            </Row>
          ))}
        </DataTable>
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            className={buttonClass}
            disabled={after.length === 0}
            onClick={() => setAfter(after.slice(0, -1))}
          >
            {root("previous")}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={!schedules.data?.next_after_id}
            onClick={() =>
              setAfter([...after, String(schedules.data?.next_after_id)])
            }
          >
            {root("next")}
          </button>
        </div>
      </QueryGate>
      {doomed ? (
        <ConfirmDelete
          question={t("confirmDelete", { name: doomed.name })}
          pending={remove.isPending}
          onCancel={() => setDoomed(null)}
          onConfirm={() => remove.mutate(doomed.schedule_id)}
        />
      ) : null}
    </Page>
  );
}
