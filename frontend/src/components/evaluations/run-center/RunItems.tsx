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

export function RunItems({ run }: { run: RunDetail }) {
  return run.engine === "v2" ? (
    <ItemTable run={run} />
  ) : (
    <LegacyResults run={run} />
  );
}

/** Runs of the single task engine have results but no items. */
function LegacyResults({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runCenter.items");
  return (
    <Panel title={t("title")}>
      <DataTable caption={t("title")} headers={[t("question"), t("answer")]}>
        {run.results.items.map((result) => (
          <Row key={result.evaluation_result_id}>
            <Cell>
              <bdi>{result.question}</bdi>
            </Cell>
            <Cell>
              {result.answer_restricted ? (
                <em>{t("restricted")}</em>
              ) : (
                <bdi>{result.generated_answer || t("noAnswer")}</bdi>
              )}
            </Cell>
          </Row>
        ))}
      </DataTable>
    </Panel>
  );
}

function ItemTable({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runCenter.items");
  const root = useTranslations("evaluations.runCenter");
  const [filters, setFilters] = useState<ItemFilters>({});
  const [cursors, setCursors] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const params = { ...filters, cursor: cursors.at(-1), limit: 25 };
  const interval = useRealtimeAwareInterval(
    isActiveRun(run.status) ? 5_000 : false,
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
            change({ status: event.target.value || undefined })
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
                  onClick={() => setSelected(entry.item_id)}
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
        />
      ) : null}
    </Panel>
  );
}
