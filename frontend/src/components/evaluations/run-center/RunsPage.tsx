"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { listRuns } from "@/lib/api/evaluation-runs";
import { listEvaluationSets } from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import {
  isActiveRun,
  percent,
  shortId,
  usd,
} from "@/lib/evaluations/run-format";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

import { StartRunDialog } from "./StartRunDialog";
import {
  buttonClass,
  Cell,
  DataTable,
  inputClass,
  linkClass,
  Page,
  primaryClass,
  QueryGate,
  Row,
  useCanManage,
} from "./ui";

const PAGE = 20;
export const RUN_STATUSES = [
  "queued",
  "running",
  "completed",
  "failed",
  "cancelling",
  "cancelled",
] as const;

export function RunsPage() {
  const t = useTranslations("evaluations.runCenter");
  const router = useRouter();
  const canManage = useCanManage();
  const [starting, setStarting] = useState(false);
  const [status, setStatus] = useState("");
  const [setId, setSetId] = useState("");
  const [offset, setOffset] = useState(0);

  const sets = useQuery({
    queryKey: queryKeys.evaluations.sets,
    queryFn: () => listEvaluationSets({ limit: 100, offset: 0 }),
  });
  const params = {
    status: status || undefined,
    evaluation_set_id: setId || undefined,
    limit: PAGE,
    offset,
  };
  // Polls only while a listed run is active, and never after an error.
  const interval = useRealtimeAwareInterval(
    (query: {
      state: { status: string; data?: { items: { status: string }[] } };
    }) =>
      query.state.status !== "error" &&
      query.state.data?.items.some((run) => isActiveRun(run.status))
        ? 5_000
        : false,
  );
  const runs = useQuery({
    queryKey: queryKeys.evaluations.runs(params),
    queryFn: () => listRuns(params),
    refetchInterval: interval,
  });
  const names = new Map(
    sets.data?.items.map((item) => [item.evaluation_set_id, item.name]),
  );
  const items = runs.data?.items ?? [];

  return (
    <Page
      title={t("runs.title")}
      actions={
        canManage ? (
          <button
            type="button"
            className={primaryClass}
            onClick={() => setStarting(true)}
          >
            {t("runs.start")}
          </button>
        ) : null
      }
    >
      <div className="flex flex-wrap gap-2">
        <select
          aria-label={t("runs.status")}
          className={`${inputClass} sm:w-48`}
          value={status}
          onChange={(event) => {
            setStatus(event.target.value);
            setOffset(0);
          }}
        >
          <option value="">{t("runs.anyStatus")}</option>
          {RUN_STATUSES.map((value) => (
            <option key={value} value={value}>
              {t(`status.${value}`)}
            </option>
          ))}
        </select>
        <select
          aria-label={t("runs.dataset")}
          className={`${inputClass} sm:w-64`}
          value={setId}
          onChange={(event) => {
            setSetId(event.target.value);
            setOffset(0);
          }}
        >
          <option value="">{t("runs.anyDataset")}</option>
          {[...names].map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <QueryGate
        query={runs}
        empty={items.length === 0}
        emptyTitle={t("runs.empty")}
      >
        <DataTable
          caption={t("runs.title")}
          headers={[
            t("runs.run"),
            t("runs.dataset"),
            t("runs.status"),
            t("runs.progress"),
            t("runs.cost"),
            t("runs.created"),
          ]}
        >
          {items.map((run) => (
            <Row key={run.evaluation_run_id}>
              <Cell>
                <Link
                  className={linkClass}
                  href={`/evaluations/runs/${run.evaluation_run_id}`}
                >
                  {run.run_name || shortId(run.evaluation_run_id)}
                </Link>
              </Cell>
              <Cell>
                <bdi>
                  {names.get(run.evaluation_set_id) ??
                    shortId(run.evaluation_set_id)}
                </bdi>
              </Cell>
              <Cell>{t(`status.${run.status}`)}</Cell>
              <Cell>
                {run.progress?.items_total
                  ? `${percent(run.progress.items_done, run.progress.items_total)}%`
                  : "-"}
              </Cell>
              <Cell>{usd(run.totals?.cost_usd)}</Cell>
              <Cell>{new Date(run.created_at).toLocaleString()}</Cell>
            </Row>
          ))}
        </DataTable>
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            className={buttonClass}
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
          >
            {t("previous")}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={offset + PAGE >= (runs.data?.total ?? 0)}
            onClick={() => setOffset(offset + PAGE)}
          >
            {t("next")}
          </button>
        </div>
      </QueryGate>
      {starting ? (
        <StartRunDialog
          onClose={() => setStarting(false)}
          onStarted={(runId) => router.push(`/evaluations/runs/${runId}`)}
        />
      ) : null}
    </Page>
  );
}
