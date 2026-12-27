"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { useMoneyText } from "@/components/evaluations/shared/metrics";
import type { RunDetail } from "@/lib/api/evaluation-runs";
import {
  isActiveRun,
  percent,
  record,
  records,
} from "@/lib/evaluations/run-format";

/** How far the check is, and why it stopped. */
export function RunNotice({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.run");
  const money = useMoneyText();
  const progress = run.progress;
  const active = isActiveRun(run.status);
  const labels = records(record(run.config).comparison_targets);
  const targets = progress?.targets ?? [];
  const bar = (label: string, done: number, total: number) => (
    <label key={label} className="block text-sm">
      <span className="text-app-ink-muted">
        {t("progress", { label, done, total, percent: percent(done, total) })}
      </span>
      <progress
        className="accent-app-accent mt-1 block w-full max-w-xl"
        max={total}
        value={done}
      />
    </label>
  );
  return (
    <>
      {run.status === "failed" ? (
        <Notice tone="danger">
          {t("failed")} {run.failure_reason ?? run.error_code}
        </Notice>
      ) : null}
      {run.outcome === "budget_exceeded" ? (
        <Notice tone="warning">
          {t("budget", { spent: money(run.totals?.cost_usd) })}
        </Notice>
      ) : null}
      {run.totals?.cost_limit_enforced === false ? (
        <Notice tone="warning">{t("limitUnenforced")}</Notice>
      ) : null}
      {!active && progress?.items_errored ? (
        <Notice tone="warning">
          {t("errored", { count: progress.items_errored })}
        </Notice>
      ) : null}
      {active ? (
        <div role="status" className="space-y-3">
          {progress?.items_total ? (
            <>
              {bar(t("all"), progress.items_done, progress.items_total)}
              {targets.length > 1
                ? targets.map((target) =>
                    bar(
                      String(
                        labels[target.target_index]?.label ??
                          t("target", { number: target.target_index + 1 }),
                      ),
                      target.items_done,
                      target.items_total,
                    ),
                  )
                : null}
            </>
          ) : (
            <p className="text-app-ink-muted text-sm">{t("waiting")}</p>
          )}
        </div>
      ) : null}
    </>
  );
}
