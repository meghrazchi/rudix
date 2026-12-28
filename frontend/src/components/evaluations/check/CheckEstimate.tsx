"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { useMoneyText } from "@/components/evaluations/shared/metrics";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { dryRun, type RunOptions } from "@/lib/api/evaluation-runs";
import { record } from "@/lib/evaluations/run-format";

/** What the check would do and cost. The server counts; nothing is started. */
export function CheckEstimate({
  setId,
  options,
}: {
  setId: string;
  options: RunOptions;
}) {
  const t = useTranslations("evaluations.check.estimate");
  const money = useMoneyText();
  const errorText = useErrorText();
  const query = useQuery({
    queryKey: ["evaluations", "estimate", setId, options],
    queryFn: () => dryRun(setId, options),
    retry: false,
    refetchOnWindowFocus: false,
  });
  if (query.isPending) {
    return (
      <p role="status" className="text-app-ink-muted">
        {t("working")}
      </p>
    );
  }
  if (query.isError) {
    return (
      <Notice tone="warning">
        {t("failed")} {errorText(query.error)}
      </Notice>
    );
  }
  const result = query.data;
  const estimate = record(result.estimate);
  const { cost_usd_low: low, cost_usd_high: high } = estimate;
  const known =
    estimate.unpriced !== true &&
    typeof low === "number" &&
    typeof high === "number";
  const { judge } = result;
  return (
    <div role="status" className="border-app-border rounded-lg border p-4">
      <p className="text-app-ink font-medium">
        {known
          ? t("cost", { low: money(low), high: money(high) })
          : t("unpriced")}
      </p>
      <p className="text-app-ink-muted mt-1">
        {t("questions", { count: result.questions })}
        {result.items > result.questions
          ? ` ${t("answers", { count: result.items })}`
          : ""}
        {result.dataset_version
          ? ` ${t("version", { version: result.dataset_version })}`
          : ""}
      </p>
      {result.draft ? (
        <p className="text-app-ink-muted mt-1">{t("draft")}</p>
      ) : null}
      {judge?.same_model_as_answer ? (
        <p className="text-app-ink-muted mt-1">{t("judgeSame")}</p>
      ) : null}
      {judge?.blocked ? (
        <p className="text-app-warning mt-1">{t("judgeBlocked")}</p>
      ) : null}
      {result.within_item_limit ? null : (
        <p role="alert" className="text-app-danger mt-1">
          {t("tooMany")}
        </p>
      )}
    </div>
  );
}
