"use client";

import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { StatTile } from "@/components/ui/StatTile";
import type { GraphObservabilitySnapshot } from "@/lib/api/graph-observability";

const TOP_TYPES = 8;

/** Size of the graph, how reliably it fills, and how questions use it. */
export function GraphFigures({ data }: { data: GraphObservabilitySnapshot }) {
  const t = useTranslations("graphHealth");
  const overview = useTranslations("adminOverview.charts");
  const figures = useFigures();
  const { extraction, entities, relations, queries, trends } = data;
  const percent = (value: number | null) =>
    value === null ? null : figures.percent(value);
  const seconds = (ms: number | null) =>
    ms === null ? null : figures.seconds(ms);
  const known = <T,>(missing: boolean, value: T) => (missing ? null : value);
  const failures = trends.filter(
    (point) =>
      point.extraction_failure_rate !== null ||
      point.graphrag_failure_rate !== null ||
      point.fallback_rate !== null,
  );
  const types = [...entities.by_type]
    .sort((left, right) => right.count - left.count)
    .slice(0, TOP_TYPES);

  return (
    <>
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label={t("entities")}
          value={known(
            entities.telemetry_missing,
            figures.number(entities.total_entities),
          )}
          emptyHint={t("noEntities")}
        />
        <StatTile
          label={t("relations")}
          value={known(
            relations.telemetry_missing,
            figures.number(relations.total_relations),
          )}
          emptyHint={t("noEntities")}
        />
        <StatTile
          label={t("read")}
          value={percent(extraction.success_rate)}
          emptyHint={t("noRuns")}
        />
        <StatTile
          label={t("answered")}
          value={percent(
            queries.failure_rate === null ? null : 1 - queries.failure_rate,
          )}
          emptyHint={t("noQuestions")}
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartFrame
          kind="line"
          title={t("failures")}
          summary={t("failuresSummary", {
            documents: extraction.failed,
            questions: queries.graphrag_failures,
          })}
          categoryLabel={overview("day")}
          series={[
            { key: "extraction", label: t("documents") },
            { key: "questions", label: t("questions") },
            { key: "fallback", label: t("withoutGraph") },
          ]}
          rows={failures.map((point) => ({
            category: figures.day(point.day),
            values: {
              extraction: point.extraction_failure_rate,
              questions: point.graphrag_failure_rate,
              fallback: point.fallback_rate,
            },
          }))}
          formatValue={figures.percent}
          emptyHint={t("noRuns")}
        />
        <ChartFrame
          kind="bar"
          title={t("types")}
          summary={
            types.length > 0
              ? t("typesSummary", { type: types[0].entity_type })
              : ""
          }
          categoryLabel={t("type")}
          series={[{ key: "count", label: t("entities") }]}
          rows={types.map((type) => ({
            category: type.entity_type,
            values: { count: type.count },
          }))}
          formatValue={figures.number}
          emptyHint={t("noEntities")}
        />
      </div>
      <FactList
        facts={[
          {
            label: t("facts.runs"),
            value: figures.number(extraction.total_runs),
          },
          {
            label: t("facts.failed"),
            value: figures.number(extraction.failed),
          },
          {
            label: t("facts.running"),
            value: figures.number(extraction.running),
          },
          {
            label: t("facts.skipped"),
            value: figures.number(extraction.skipped),
          },
          {
            label: t("facts.entityConfidence"),
            value: percent(entities.avg_confidence),
          },
          {
            label: t("facts.uncertainEntities"),
            value: figures.number(entities.low_confidence_count),
          },
          {
            label: t("facts.relationConfidence"),
            value: percent(relations.avg_confidence),
          },
          {
            label: t("facts.uncertainRelations"),
            value: figures.number(relations.low_confidence_count),
          },
          {
            label: t("facts.questions"),
            value: figures.number(queries.graphrag_queries),
          },
          {
            label: t("facts.time"),
            value: seconds(queries.avg_latency_ms),
          },
          {
            label: t("facts.slowest"),
            value: seconds(queries.p95_latency_ms),
          },
          {
            label: t("facts.perQuestion"),
            value:
              queries.avg_expansion_size === null
                ? null
                : figures.number(queries.avg_expansion_size),
          },
          {
            label: t("facts.withoutGraph"),
            value: percent(queries.fallback_rate),
          },
          {
            label: t("facts.databaseErrors"),
            value: figures.number(queries.cypher_failures),
          },
          {
            label: t("facts.databaseErrorShare"),
            value: percent(queries.cypher_failure_rate),
          },
        ]}
      />
    </>
  );
}
