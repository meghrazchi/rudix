"use client";

import { useTranslations } from "next-intl";

import { FigureTable } from "@/components/admin/insights/FigureTable";
import { useFigures } from "@/components/admin/insights/use-figures";
import type { GraphAlertThresholds } from "@/lib/api/graph-observability";

/** From which values the page warns, and the server setting behind each. */
export function GraphLimits({ limits }: { limits: GraphAlertThresholds }) {
  const t = useTranslations("graphHealth.limits");
  const figures = useFigures();
  const rows = [
    {
      id: "extraction",
      value: figures.percent(limits.extraction_failure_rate_max),
      setting: "GRAPH_ALERT_EXTRACTION_FAILURE_RATE_MAX",
    },
    {
      id: "questions",
      value: figures.percent(limits.query_failure_rate_max),
      setting: "GRAPH_ALERT_QUERY_FAILURE_RATE_MAX",
    },
    {
      id: "fallback",
      value: figures.percent(limits.graphrag_fallback_rate_max),
      setting: "GRAPH_ALERT_GRAPHRAG_FALLBACK_RATE_MAX",
    },
    {
      id: "uncertain",
      value: figures.percent(limits.low_confidence_entity_rate_max),
      setting: "GRAPH_ALERT_LOW_CONFIDENCE_ENTITY_RATE_MAX",
    },
    {
      id: "time",
      value: figures.seconds(limits.query_latency_ms_max),
      setting: "GRAPH_ALERT_QUERY_LATENCY_MS_MAX",
    },
  ] as const;
  return (
    <details>
      <summary className="app-focus text-app-ink cursor-pointer rounded text-sm font-medium">
        {t("title")}
      </summary>
      <p className="text-app-ink-muted my-3 text-sm">{t("hint")}</p>
      <FigureTable
        label={t("title")}
        rows={rows}
        rowId={(row) => row.id}
        columns={[
          { id: "name", header: t("name"), cell: (row) => t(row.id) },
          {
            id: "value",
            header: t("value"),
            align: "end",
            cell: (row) => row.value,
          },
          {
            id: "setting",
            header: t("setting"),
            wideOnly: true,
            cell: (row) => <code dir="ltr">{row.setting}</code>,
          },
        ]}
      />
    </details>
  );
}
