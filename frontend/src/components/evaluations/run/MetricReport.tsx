"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Section } from "@/components/admin/kit/Section";
import {
  useMetricName,
  useMetricValue,
} from "@/components/evaluations/shared/metrics";
import type { TableFilter } from "@/components/ui/table/types";
import {
  record,
  records,
  text,
  type JsonRecord,
} from "@/lib/evaluations/run-format";

const FAMILIES = ["retrieval", "answer", "judge"] as const;

type Row = { key: string; block: JsonRecord };

/** The measured blocks of a report, or of one group of its questions. */
function rowsOf(scope: JsonRecord): Row[] {
  const metrics = record(scope.metrics);
  const blocks = [
    ...FAMILIES.map((family) => [family, record(metrics[family])] as const),
    ["refusal", record(scope.refusal)] as const,
  ];
  return blocks.flatMap(([family, values]) =>
    Object.entries(values)
      .map(([name, block]) => ({
        key: `${family}.${name}`,
        block: record(block),
      }))
      .filter(({ block }) => typeof block.value === "number"),
  );
}

/** The report of the newer engine: how sure each number is, and who measured it. */
export function MetricReport({ summary }: { summary: JsonRecord }) {
  const t = useTranslations("evaluations.report");
  const metricName = useMetricName();
  const metricValue = useMetricValue();
  const [target, setTarget] = useState(0);
  const [group, setGroup] = useState<string | null>(null);
  const targets = records(summary.comparison_targets);
  const report = record(
    targets[target]?.metric_report ?? summary.metric_report,
  );
  if (!report.metrics) return null;

  const breakdowns = record(report.breakdowns);
  const groups = Object.entries(breakdowns).flatMap(([dimension, values]) =>
    Object.entries(record(values)).map(([value, scope]) => ({
      id: `${dimension}=${value}`,
      label: `${dimension.replaceAll("_", " ")}: ${value}`,
      scope: record(scope),
    })),
  );
  const chosen = groups.find((entry) => entry.id === group);
  const filters: TableFilter[] = [];
  if (targets.length > 1) {
    filters.push({
      id: "target",
      label: t("target"),
      value: String(target),
      onChange: (value) => setTarget(Number(value)),
      options: targets.map((entry, index) => ({
        value: String(index),
        label: text(entry.label) || String(index + 1),
      })),
    });
  }
  if (groups.length) {
    filters.push({
      id: "group",
      label: t("group"),
      value: chosen?.id ?? null,
      onChange: setGroup,
      options: groups.map(({ id, label }) => ({ value: id, label })),
    });
  }
  return (
    <Section title={t("title")} description={t("description")}>
      <PlainTable<Row>
        label={t("title")}
        filters={filters}
        rows={rowsOf(chosen?.scope ?? report)}
        rowId={(row) => row.key}
        emptyTitle={t("empty")}
        columns={[
          {
            id: "metric",
            header: t("metric"),
            // The name of the server tells similar numbers apart.
            cell: (row) => <span title={row.key}>{metricName(row.key)}</span>,
          },
          {
            id: "value",
            header: t("value"),
            align: "end",
            cell: (row) => metricValue(row.key, row.block.value),
          },
          {
            id: "range",
            header: t("range"),
            align: "end",
            cell: ({ key, block }) => {
              const ci = record(block.ci);
              return typeof ci.low === "number"
                ? t("rangeOf", {
                    low: metricValue(key, ci.low),
                    high: metricValue(key, ci.high),
                  })
                : "-";
            },
          },
          {
            id: "questions",
            header: t("questions"),
            align: "end",
            cell: (row) => String(row.block.n ?? "-"),
          },
          {
            id: "method",
            header: t("method"),
            cell: ({ block }) =>
              block.method === "judge"
                ? t("byJudge")
                : block.method === "heuristic"
                  ? t("byRules")
                  : "-",
          },
        ]}
      />
    </Section>
  );
}
