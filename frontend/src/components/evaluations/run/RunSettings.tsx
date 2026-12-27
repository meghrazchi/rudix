"use client";

import { useTranslations } from "next-intl";

import { CopyField } from "@/components/admin/kit/CopyField";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import {
  useMetricName,
  useMetricValue,
  useMoneyText,
} from "@/components/evaluations/shared/metrics";
import type { RunDetail } from "@/lib/api/evaluation-runs";
import { record, records, text } from "@/lib/evaluations/run-format";

const EXECUTORS = ["chat_pipeline", "legacy_rag", "agent_task"];
const SPLITS = ["all", "test", "dev"];
const JUDGED = ["faithfulness", "answer_relevance", "correctness"];

/** How the check was set up. A default of the server is named as one. */
export function RunSettings({ run }: { run: RunDetail }) {
  const t = useTranslations("evaluations.runSettings");
  const check = useTranslations("evaluations.check");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const money = useMoneyText();
  const config = record(run.config);
  const standard = t("standard");
  const documents = Array.isArray(config.selected_document_ids)
    ? config.selected_document_ids.length
    : 0;
  const splittings = records(config.comparison_targets).map(
    (target, index) => text(target.label) || t("target", { number: index + 1 }),
  );
  const options = record(config.metric_options);
  const judged = JUDGED.filter((name) => options[name] === true);
  const number = (value: unknown) =>
    typeof value === "number" ? String(value) : standard;
  const executor = text(run.executor) || text(config.executor);
  const split = text(config.split) || text(config.dataset_split);

  const items = [
    {
      label: check("modelName"),
      value: text(config.model_name) || run.model_profile_key || standard,
    },
    { label: check("topK"), value: number(config.top_k) },
    {
      label: check("rerank"),
      value: config.rerank === false ? t("no") : t("yes"),
    },
    {
      label: check("documents"),
      value: documents ? t("documents", { count: documents }) : t("all"),
    },
    {
      label: check("chunking"),
      value: splittings.length ? splittings.join(", ") : standard,
    },
    {
      label: check("judge"),
      value: judged.length ? judged.map(metricName).join(", ") : t("no"),
    },
  ];
  if (run.engine === "v2") {
    items.push(
      { label: check("trials"), value: number(config.trials) },
      {
        label: check("split"),
        value: SPLITS.includes(split) ? check(`splits.${split}`) : standard,
      },
      {
        label: check("executor"),
        value: EXECUTORS.includes(executor)
          ? check(`executors.${executor}`)
          : standard,
      },
      {
        label: check("maxCost"),
        value:
          typeof config.max_cost_usd === "number"
            ? money(config.max_cost_usd)
            : t("noLimit"),
      },
    );
  }
  if (run.totals) {
    items.push(
      { label: t("cost"), value: money(run.totals.cost_usd) },
      {
        label: t("tokens"),
        value: metricValue(
          "tokens",
          run.totals.input_tokens + run.totals.output_tokens,
        ),
      },
    );
  }
  return (
    <div className="space-y-8">
      <Facts columns={3} items={items} />
      <Disclosure label={t("support")}>
        <div className="max-w-xl space-y-4">
          <CopyField label={t("id")} value={run.evaluation_run_id} />
          {run.error_code ? (
            <CopyField label={t("errorCode")} value={run.error_code} />
          ) : null}
        </div>
      </Disclosure>
    </div>
  );
}
