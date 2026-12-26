"use client";

import { useTranslations } from "next-intl";

import type { RunDetail } from "@/lib/api/evaluation-runs";
import { percent, record, records, usd } from "@/lib/evaluations/run-format";

import { Panel } from "./ui";

/** Status, live progress (overall and per target) and totals. */
export function RunOverview({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runCenter");
  const progress = run.progress;
  const labels = records(record(run.config).comparison_targets);
  const targets = progress?.targets ?? [];
  const bar = (label: string, done: number, total: number) => (
    <label key={label} className="flex flex-col gap-1 text-sm">
      <span>
        {label}: {done}/{total} ({percent(done, total)}%)
      </span>
      <progress className="w-full" max={total || 1} value={done} />
    </label>
  );
  return (
    <Panel>
      <div className="flex flex-col gap-2" aria-live="polite">
        <p className="text-sm font-semibold">
          {t(`status.${run.status}`)}
          {run.outcome ? ` - ${t(`outcome.${run.outcome}`)}` : ""}
        </p>
        {run.failure_reason ? (
          <p className="text-sm">{run.failure_reason}</p>
        ) : null}
        {run.error_code ? (
          <p className="text-sm">
            {t("run.errorCode")}: <code>{run.error_code}</code>
          </p>
        ) : null}
        {progress?.items_total
          ? bar(t("run.items"), progress.items_done, progress.items_total)
          : null}
        {targets.length > 1
          ? targets.map((target) =>
              bar(
                String(
                  labels[target.target_index]?.label ??
                    t("run.target", { number: target.target_index + 1 }),
                ),
                target.items_done,
                target.items_total,
              ),
            )
          : null}
        {progress?.items_errored ? (
          <p className="text-sm">
            {t("run.errored", { count: progress.items_errored })}
          </p>
        ) : null}
        <p className="text-sm">
          {t("run.totals", {
            input: run.totals?.input_tokens ?? 0,
            output: run.totals?.output_tokens ?? 0,
            cost: usd(run.totals?.cost_usd),
          })}
        </p>
        {run.totals && run.totals.cost_limit_enforced === false ? (
          <p role="alert" className="text-sm font-semibold">
            {t("run.limitUnenforced")}
          </p>
        ) : null}
      </div>
    </Panel>
  );
}
