"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  record,
  records,
  score,
  text,
  type JsonRecord,
} from "@/lib/evaluations/run-format";

import { Cell, DataTable, inputClass, Panel, Row } from "./ui";

const FAMILIES = ["retrieval", "answer", "judge"] as const;

function rows(scope: JsonRecord): { name: string; block: JsonRecord }[] {
  const metrics = record(scope.metrics);
  const found = FAMILIES.flatMap((family) =>
    Object.entries(record(metrics[family])).map(([name, block]) => ({
      name: `${family}.${name}`,
      block: record(block),
    })),
  );
  const refusal = Object.entries(record(scope.refusal))
    .filter(([, block]) => typeof block === "object")
    .map(([name, block]) => ({
      name: `refusal.${name}`,
      block: record(block),
    }));
  return [...found, ...refusal].filter(({ block }) => block.value != null);
}

/** The metric report: values with confidence intervals and how they were scored. */
export function RunMetrics({ summary }: { summary: unknown }) {
  const t = useTranslations("evaluations.runCenter.metrics");
  const [target, setTarget] = useState(0);
  const [group, setGroup] = useState("");
  const targets = records(record(summary).comparison_targets);
  const report = record(
    targets[target]?.metric_report ?? record(summary).metric_report,
  );
  if (!report.metrics) {
    return null;
  }
  const breakdowns = record(report.breakdowns);
  const groups = Object.entries(breakdowns).flatMap(([dimension, values]) =>
    Object.keys(record(values)).map((value) => ({ dimension, value })),
  );
  const chosen = groups.find(
    (entry) => `${entry.dimension}=${entry.value}` === group,
  );
  const scope = chosen
    ? record(record(breakdowns[chosen.dimension])[chosen.value])
    : report;

  return (
    <Panel title={t("title")}>
      <div className="mb-2 flex flex-wrap gap-2">
        {targets.length > 1 ? (
          <select
            aria-label={t("target")}
            className={`${inputClass} sm:w-64`}
            value={target}
            onChange={(event) => setTarget(Number(event.target.value))}
          >
            {targets.map((entry, index) => (
              <option key={index} value={index}>
                {text(entry.label) || index + 1}
              </option>
            ))}
          </select>
        ) : null}
        {groups.length ? (
          <select
            aria-label={t("breakdown")}
            className={`${inputClass} sm:w-64`}
            value={group}
            onChange={(event) => setGroup(event.target.value)}
          >
            <option value="">{t("wholeRun")}</option>
            {groups.map(({ dimension, value }) => (
              <option
                key={`${dimension}=${value}`}
                value={`${dimension}=${value}`}
              >
                {dimension}: {value}
              </option>
            ))}
          </select>
        ) : null}
      </div>
      <DataTable
        caption={t("title")}
        headers={[t("metric"), t("value"), t("interval"), t("n"), t("method")]}
      >
        {rows(scope).map(({ name, block }) => {
          const ci = record(block.ci);
          const method = text(block.method);
          return (
            <Row key={name}>
              <Cell>
                <code>{name}</code>
              </Cell>
              <Cell>{score(block.value)}</Cell>
              <Cell>
                {block.ci ? `${score(ci.low)} - ${score(ci.high)}` : "-"}
              </Cell>
              <Cell>{String(block.n ?? "-")}</Cell>
              <Cell>
                {method === "judge" || method === "heuristic"
                  ? t(method)
                  : method}
              </Cell>
            </Row>
          );
        })}
      </DataTable>
    </Panel>
  );
}
