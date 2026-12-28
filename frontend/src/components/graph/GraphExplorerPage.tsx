"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ListTemplate } from "@/components/templates/ListTemplate";
import { Tabs } from "@/components/ui/Tabs";
import { getGraphStats, type GraphStatsResponse } from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";

import { formatConfidence } from "./graph-format";
import { GraphEntitiesTab } from "./GraphEntitiesTab";
import { GraphRelationsTab } from "./GraphRelationsTab";

function GraphSummary({ stats }: { stats: GraphStatsResponse }) {
  const t = useTranslations("graphExplorer.summary");
  const parts = [
    t("entities", { n: stats.total_entities }),
    t("relations", { n: stats.total_relations }),
    stats.avg_confidence === null
      ? null
      : t("avgConfidence", { value: formatConfidence(stats.avg_confidence) }),
    stats.low_confidence_count > 0
      ? t("lowConfidence", { n: stats.low_confidence_count })
      : null,
  ].filter((part): part is string => part !== null);
  return (
    <p className="text-app-ink-muted flex flex-wrap gap-x-4 gap-y-1 text-sm">
      {parts.map((part) => (
        <span key={part}>{part}</span>
      ))}
    </p>
  );
}

export function GraphExplorerPage() {
  const t = useTranslations("graphExplorer");
  const tNav = useTranslations("nav.items.graph");
  const statsQuery = useQuery({
    queryKey: queryKeys.graph.stats,
    queryFn: () => getGraphStats(),
    staleTime: 60_000,
  });
  const stats = statsQuery.data?.graph_available ? statsQuery.data : null;

  return (
    <ListTemplate
      title={tNav("label")}
      description={tNav("description")}
      summary={stats ? <GraphSummary stats={stats} /> : null}
    >
      <Tabs
        label={t("tabsLabel")}
        tabs={[
          {
            id: "entities",
            label: t("entities"),
            content: <GraphEntitiesTab stats={stats} />,
          },
          {
            id: "relationships",
            label: t("relationships"),
            content: <GraphRelationsTab />,
          },
        ]}
      />
    </ListTemplate>
  );
}
