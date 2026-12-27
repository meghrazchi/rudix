"use client";

import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";

/** Worse numbers first. */
const VERDICTS = [
  "worse",
  "better",
  "same",
  "tooFew",
  "otherJudge",
  "unclear",
] as const;

export type MetricChange = {
  metric: string;
  before: number | null;
  after: number | null;
  difference: number | null;
  range?: { low: number; high: number } | null;
  verdict: (typeof VERDICTS)[number];
};

/** Each number before and after, and whether the difference means something. */
export function MetricChanges({ changes }: { changes: MetricChange[] }) {
  const t = useTranslations("evaluations.compare");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const rows = [...changes].sort(
    (a, b) => VERDICTS.indexOf(a.verdict) - VERDICTS.indexOf(b.verdict),
  );
  const signed = (metric: string, value: number | null) =>
    typeof value === "number" && value > 0
      ? `+${metricValue(metric, value)}`
      : metricValue(metric, value);
  return (
    <Section title={t("numbers")} description={t("numbersHint")}>
      <PlainTable<MetricChange>
        label={t("numbers")}
        rows={rows}
        rowId={(row) => row.metric}
        emptyTitle={t("noNumbers")}
        columns={[
          {
            id: "metric",
            header: t("number"),
            cell: (row) => (
              <span title={row.metric}>{metricName(row.metric)}</span>
            ),
          },
          {
            id: "result",
            header: t("result"),
            cell: ({ verdict }) => (
              <StateText
                tone={verdict === "worse" ? "danger" : "neutral"}
                label={t(`verdicts.${verdict}`)}
              />
            ),
          },
          {
            id: "before",
            header: t("before"),
            align: "end",
            cell: (row) => metricValue(row.metric, row.before),
          },
          {
            id: "after",
            header: t("after"),
            align: "end",
            cell: (row) => metricValue(row.metric, row.after),
          },
          {
            id: "difference",
            header: t("difference"),
            align: "end",
            cell: ({ metric, difference, range }) =>
              range ? (
                <span
                  title={t("range", {
                    low: signed(metric, range.low),
                    high: signed(metric, range.high),
                  })}
                >
                  {signed(metric, difference)}
                </span>
              ) : (
                signed(metric, difference)
              ),
          },
        ]}
      />
    </Section>
  );
}
