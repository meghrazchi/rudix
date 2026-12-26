"use client";

import { useTranslations } from "next-intl";

import type { DryRun } from "@/lib/api/evaluation-runs";
import { record, usd } from "@/lib/evaluations/run-format";

/** The dry run: what would be measured and roughly what it costs. */
export function RunEstimate({ result }: { result: DryRun }) {
  const t = useTranslations("evaluations.runCenter.estimate");
  const estimate = record(result.estimate);
  const number = (value: unknown) => (typeof value === "number" ? value : null);
  const low = number(estimate.cost_usd_low);
  const high = number(estimate.cost_usd_high);
  return (
    <section
      aria-label={t("title")}
      className="border-foreground/15 rounded border p-2 text-sm"
    >
      <p className="font-medium">{t("title")}</p>
      <p>{t("items", { items: result.items, questions: result.questions })}</p>
      <p>
        {t("tokens", {
          input: number(estimate.input_tokens) ?? 0,
          output: number(estimate.output_tokens) ?? 0,
        })}
      </p>
      <p>
        {estimate.unpriced === true || low === null || high === null
          ? t("unpriced")
          : t("cost", { low: usd(low), high: usd(high) })}
      </p>
      {result.max_cost_usd != null ? (
        <p>{t("limit", { limit: usd(result.max_cost_usd) })}</p>
      ) : null}
      {result.draft ? <p>{t("draft")}</p> : null}
      {!result.engine_v2 ? <p>{t("oldEngine")}</p> : null}
      {!result.within_item_limit ? <p role="alert">{t("tooMany")}</p> : null}
      {result.judge ? (
        <p>
          {t("judge", {
            provider: result.judge.provider,
            model: result.judge.model,
          })}
          {result.judge.blocked ? ` ${t("judgeBlocked")}` : ""}
          {result.judge.same_model_as_answer ? ` ${t("judgeSame")}` : ""}
        </p>
      ) : null}
    </section>
  );
}
