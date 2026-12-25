"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  FROM_SM,
  PlainCell,
  PlainTable,
} from "@/components/documents/PlainTable";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import { listGraphRelationships } from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";

import { formatConfidence, parseConfidence } from "./graph-format";
import { GraphPager } from "./GraphPager";
import { EntityLink } from "./EntityLink";
import { GRAPH_PAGE_SIZE, useGraphFilters } from "./useGraphFilters";

const NO_FILTERS = { relType: "", minConfidence: "" };

/** Every relationship of the graph, from one entity to the other. */
export function GraphRelationsTab() {
  const t = useTranslations("graphExplorer");
  const ctl = useGraphFilters(NO_FILTERS);
  const { filters, page } = ctl.applied;
  const params = {
    rel_type: filters.relType.trim() || undefined,
    min_confidence: parseConfidence(filters.minConfidence),
    skip: page * GRAPH_PAGE_SIZE,
    limit: GRAPH_PAGE_SIZE,
  };
  const query = useQuery({
    queryKey: queryKeys.graph.relationships(params),
    queryFn: () => listGraphRelationships(params),
    placeholderData: (previous) => previous,
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="w-full sm:w-64">
          <Input
            type="search"
            aria-label={t("filters.relationshipType")}
            value={ctl.filters.relType}
            onChange={(event) => ctl.setFilter("relType", event.target.value)}
            placeholder={t("filters.relationshipType")}
          />
        </div>
        <div className="w-52">
          <Input
            type="number"
            min="0"
            max="1"
            step="0.05"
            aria-label={t("filters.minimumConfidence")}
            value={ctl.filters.minConfidence}
            onChange={(event) =>
              ctl.setFilter("minConfidence", event.target.value)
            }
            placeholder={t("filters.minimumConfidence")}
          />
        </div>
        {ctl.isFiltered ? (
          <Button variant="ghost" size="sm" onClick={ctl.clear}>
            {t("clearFilters")}
          </Button>
        ) : null}
      </div>

      {query.error ? (
        <ErrorState
          title={t("errors.relationsUnavailable")}
          description={getApiErrorMessage(query.error)}
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : !query.data ? (
        <LoadingState title={t("relationship.loading")} />
      ) : query.data.items.length === 0 ? (
        <EmptyState
          title={t("relationship.emptyTitle")}
          description={t("relationship.emptyDescription")}
          action={
            ctl.isFiltered ? (
              <Button onClick={ctl.clear}>{t("clearFilters")}</Button>
            ) : undefined
          }
        />
      ) : (
        <PlainTable
          columns={[
            { label: t("columns.fromEntity") },
            { label: t("columns.relation") },
            { label: t("columns.toEntity") },
            { label: t("columns.confidence"), className: FROM_SM },
            { label: t("columns.status"), className: FROM_SM },
          ]}
          footer={
            <GraphPager
              label={t("relationship.showing", {
                shown: query.data.items.length,
                total: query.data.total,
              })}
              page={page}
              hasNext={query.data.has_more}
              onPage={ctl.setPage}
            />
          }
        >
          {query.data.items.map((item) => (
            <tr
              key={
                item.relation_id ??
                `${item.from_entity_id}-${item.rel_type}-${item.to_entity_id}`
              }
              className="hover:bg-app-subtle"
            >
              <PlainCell>
                <EntityLink entityId={item.from_entity_id} />
              </PlainCell>
              <PlainCell>{item.rel_type}</PlainCell>
              <PlainCell>
                <EntityLink entityId={item.to_entity_id} />
              </PlainCell>
              <PlainCell className={FROM_SM}>
                {formatConfidence(item.confidence)}
              </PlainCell>
              <PlainCell className={FROM_SM}>{item.status ?? "-"}</PlainCell>
            </tr>
          ))}
        </PlainTable>
      )}
    </div>
  );
}
