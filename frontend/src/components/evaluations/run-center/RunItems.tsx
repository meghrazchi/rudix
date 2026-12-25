"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  listRunItems,
  type ItemFilters,
  type RunDetail,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { isActiveRun, score } from "@/lib/evaluations/run-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

import { RunItemPanel } from "./RunItemPanel";
import {
  buttonClass,
  Cell,
  DataTable,
  inputClass,
  linkClass,
  Panel,
  QueryGate,
  Row,
} from "./ui";

const STATUSES = ["pending", "running", "scored", "errored", "skipped"];

/** The items of an engine v2 run. */
export function RunItems({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runCenter.items");
  const root = useTranslations("evaluations.runCenter");
  const [filters, setFilters] = useState<ItemFilters>({});
  const [cursors, setCursors] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const params = { ...filters, cursor: cursors.at(-1), limit: 25 };
  // The changed filter computes a comparison and is rate limited: never polled.
  const polls = isActiveRun(run.status) && !filters.changed;
  const interval = useRealtimeAwareInterval(
    (query: { state: { status: string } }) =>
      polls && query.state.status !== "error" ? 5_000 : false,
  );
  const items = useQuery({
    queryKey: queryKeys.evaluations.run(run.evaluation_run_id, {
      view: "items",
      ...params,
    }),
    queryFn: () => listRunItems(run.evaluation_run_id, params),
    refetchInterval: interval,
  });
  const change = (patch: ItemFilters) => {
    setFilters({ ...filters, ...patch });
    setCursors([]);
    setSelected(null);
  };
  const rows = items.data?.items ?? [];
  const item = rows.find((entry) => entry.item_id === selected);

  return (
    <Panel title={t("title")}>
      <div className="mb-2 flex flex-wrap gap-2">
        <select
          aria-label={t("status")}
          className={`${inputClass} sm:w-40`}
          value={filters.status ?? ""}
          onChange={(event) =>
            change({
              status:
                (event.target.value as ItemFilters["status"]) || undefined,
            })
          }
        >
          <option value="">{t("anyStatus")}</option>
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {root(`itemStatus.${value}`)}
            </option>
          ))}
        </select>
        <select
          aria-label={t("changed")}
          className={`${inputClass} sm:w-56`}
          value={filters.changed ?? ""}
          onChange={(event) =>
            change({
              changed:
                (event.target.value as ItemFilters["changed"]) || undefined,
            })
          }
        >
          <option value="">{t("anyChange")}</option>
          <option value="any">{t("changedAny")}</option>
          <option value="regressed">{root("change.regressed")}</option>
          <option value="fixed">{root("change.fixed")}</option>
        </select>
        <input
          aria-label={t("tag")}
          placeholder={t("tag")}
          className={`${inputClass} sm:w-40`}
          maxLength={64}
          value={filters.tag ?? ""}
          onChange={(event) => change({ tag: event.target.value || undefined })}
        />
      </div>
      <QueryGate
        query={items}
        empty={rows.length === 0}
        emptyTitle={t("empty")}
      >
        <DataTable
          caption={t("title")}
          headers={[
            t("question"),
            t("status"),
            t("faithfulness"),
            t("relevance"),
            t("citations"),
            t("duration"),
          ]}
        >
          {rows.map((entry) => (
            <Row key={entry.item_id}>
              <Cell>
                <button
                  type="button"
                  className={`${linkClass} text-start`}
                  aria-expanded={selected === entry.item_id}
                  onClick={() =>
                    setSelected(
                      selected === entry.item_id ? null : entry.item_id,
                    )
                  }
                >
                  <bdi>{entry.question}</bdi>
                </button>
              </Cell>
              <Cell>{root(`itemStatus.${entry.status}`)}</Cell>
              <Cell>{score(entry.result?.faithfulness_score)}</Cell>
              <Cell>{score(entry.result?.answer_relevance_score)}</Cell>
              <Cell>{score(entry.result?.citation_accuracy_score)}</Cell>
              <Cell>
                {entry.duration_ms != null ? `${entry.duration_ms} ms` : "-"}
              </Cell>
            </Row>
          ))}
        </DataTable>
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            className={buttonClass}
            disabled={cursors.length === 0}
            onClick={() => setCursors(cursors.slice(0, -1))}
          >
            {root("previous")}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={!items.data?.next_cursor}
            onClick={() =>
              setCursors([...cursors, String(items.data?.next_cursor)])
            }
          >
            {root("next")}
          </button>
        </div>
      </QueryGate>
      {item ? (
        <RunItemPanel
          key={item.item_id}
          runId={run.evaluation_run_id}
          item={item}
          reviewable={!isActiveRun(run.status) && item.status === "scored"}
          onClose={() => setSelected(null)}
        />
      ) : null}
    </Panel>
  );
}
