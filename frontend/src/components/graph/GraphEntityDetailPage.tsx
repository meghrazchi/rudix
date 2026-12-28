"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { Button } from "@/components/ui/Button";
import { getApiErrorMessage } from "@/lib/api/errors";
import { getGraphEntity } from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

import { entityTypeLabel, formatConfidence } from "./graph-format";
import {
  AliasesPanel,
  DocumentsPanel,
  EvidencePanel,
  RelatedPanel,
} from "./GraphEntityPanels";
import {
  GraphEntityRelations,
  type RelationFilters,
} from "./GraphEntityRelations";

/** One entity of the graph, with a tab for each kind of connection. */
export function GraphEntityDetailPage({ entityId }: { entityId: string }) {
  const t = useTranslations("graphExplorer");
  const [filters, setFilters] = useState<RelationFilters>({
    relType: "",
    direction: "both",
  });
  const applied = useDebouncedValue(filters);
  const params = {
    rel_type: applied.relType.trim() || undefined,
    relationship_direction: applied.direction,
    limit: 100,
  };
  const query = useQuery({
    queryKey: queryKeys.graph.entity(entityId, params),
    queryFn: () => getGraphEntity(entityId, params),
    // The page stays in place while the relationships are filtered.
    placeholderData: (previous) =>
      previous?.entity.entity_id === entityId ? previous : undefined,
  });

  if (query.error) {
    const requestId = extractRequestIdFromError(query.error);
    return isForbiddenError(query.error) ? (
      <ForbiddenState
        title={t("entity.restrictedTitle")}
        description={t("entity.restrictedDescription")}
        requestId={requestId}
        backHref="/graph"
        backLabel={t("entity.back")}
      />
    ) : (
      <ErrorState
        title={t("entity.unavailable")}
        description={getApiErrorMessage(query.error)}
        error={query.error}
        requestId={requestId}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (query.isLoading) return <LoadingState title={t("entity.loading")} />;
  if (!query.data) {
    return (
      <EmptyState
        title={t("entity.notFoundTitle")}
        description={t("entity.notFoundDescription")}
        action={<Button href="/graph">{t("entity.back")}</Button>}
      />
    );
  }

  const detail = query.data;
  const { entity, summary } = detail;
  const panel = { detail, entityId };
  return (
    <DetailTemplate
      title={entity.canonical_name}
      back={{ href: "/graph", label: t("entity.back") }}
      facts={[
        {
          label: t("columns.type"),
          value: entityTypeLabel(entity.entity_type, t),
        },
        {
          label: t("columns.confidence"),
          value: formatConfidence(entity.confidence),
        },
        {
          label: t("columns.status"),
          value: entity.resolution_status ?? "-",
        },
        {
          label: t("columns.updated"),
          value: entity.last_updated_at ? (
            <RelativeDate value={entity.last_updated_at} />
          ) : (
            "-"
          ),
        },
        {
          label: t("entity.id"),
          value: <span className="break-all">{entity.entity_id}</span>,
        },
      ]}
      tabs={[
        {
          id: "relationships",
          label: t("entity.tabs.relationships"),
          count: summary.relationship_count,
          content: (
            <GraphEntityRelations
              detail={detail}
              filters={filters}
              onFilter={setFilters}
            />
          ),
        },
        {
          id: "evidence",
          label: t("entity.tabs.evidence"),
          count: summary.evidence_count,
          content: <EvidencePanel {...panel} />,
        },
        {
          id: "documents",
          label: t("entity.tabs.documents"),
          count: summary.connected_document_count,
          content: <DocumentsPanel {...panel} />,
        },
        {
          id: "related",
          label: t("entity.tabs.related"),
          count: summary.connected_entity_count,
          content: <RelatedPanel {...panel} />,
        },
        {
          id: "aliases",
          label: t("entity.tabs.aliases"),
          count: summary.alias_count,
          content: <AliasesPanel {...panel} />,
        },
      ]}
    />
  );
}
