"use client";

import { Search, SlidersHorizontal } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import {
  FROM_LG,
  FROM_SM,
  PlainCell,
  PlainTable,
} from "@/components/documents/PlainTable";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listGraphEntities,
  type GraphEntitySearchItem,
  type GraphStatsResponse,
} from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

import {
  ENTITY_TYPES,
  entityTypeLabel,
  formatConfidence,
  parseConfidence,
  type GraphDirection,
} from "./graph-format";
import { GraphPager } from "./GraphPager";
import { EntityLink } from "./EntityLink";
import { GRAPH_PAGE_SIZE, useGraphFilters } from "./useGraphFilters";

const NO_FILTERS = {
  query: "",
  entityType: "",
  minConfidence: "",
  sourceDocumentId: "",
  sourceConnector: "",
  relType: "",
  direction: "both",
};

type EntityFilters = ReturnType<typeof useGraphFilters<typeof NO_FILTERS>>;

function EntityFilterBar({
  ctl,
  stats,
}: {
  ctl: EntityFilters;
  stats: GraphStatsResponse | null;
}) {
  const t = useTranslations("graphExplorer");
  const { filters, setFilter } = ctl;
  const counts = new Map(
    stats?.entities_by_type.map((item) => [item.entity_type, item.count]),
  );
  // The known types first, then what this graph has on top of them.
  const types = new Set([...ENTITY_TYPES, ...counts.keys()]);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-full sm:w-80">
        <Search
          aria-hidden="true"
          className="text-app-ink-subtle pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label={t("search")}
          value={filters.query}
          onChange={(event) => setFilter("query", event.target.value)}
          placeholder={t("filters.searchPlaceholder")}
          className="ps-9!"
        />
      </div>
      <div className="w-52">
        <Field hideLabel label={t("filters.entityType")}>
          <Select
            value={filters.entityType}
            onChange={(event) => setFilter("entityType", event.target.value)}
          >
            <option value="">{t("filters.allEntityTypes")}</option>
            {[...types].map((type) => (
              <option key={type} value={type}>
                {entityTypeLabel(type, t)}
                {counts.has(type) ? ` (${counts.get(type)})` : ""}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <div className="ms-auto sm:ms-0">
        <Popover
          label={t("filtersButton")}
          icon={<SlidersHorizontal aria-hidden="true" className="h-4 w-4" />}
        >
          <div className="w-72 space-y-4 p-4">
            <Field label={t("filters.minimumConfidence")}>
              <Input
                type="number"
                min="0"
                max="1"
                step="0.05"
                value={filters.minConfidence}
                onChange={(e) => setFilter("minConfidence", e.target.value)}
                placeholder="0.75"
              />
            </Field>
            <Field label={t("filters.sourceDocument")}>
              <Input
                value={filters.sourceDocumentId}
                onChange={(e) => setFilter("sourceDocumentId", e.target.value)}
                placeholder={t("filters.documentId")}
              />
            </Field>
            <Field label={t("filters.sourceConnector")}>
              <Input
                value={filters.sourceConnector}
                onChange={(e) => setFilter("sourceConnector", e.target.value)}
                placeholder="confluence"
              />
            </Field>
            <Field label={t("filters.relationshipType")}>
              <Input
                value={filters.relType}
                onChange={(e) => setFilter("relType", e.target.value)}
                placeholder="OWNS"
              />
            </Field>
            <Field label={t("filters.relationshipDirection")}>
              <Select
                value={filters.direction}
                onChange={(e) => setFilter("direction", e.target.value)}
              >
                <option value="both">{t("directions.both")}</option>
                <option value="out">{t("directions.out")}</option>
                <option value="in">{t("directions.in")}</option>
              </Select>
            </Field>
          </div>
        </Popover>
      </div>
      {ctl.isFiltered ? (
        <Button variant="ghost" size="sm" onClick={ctl.clear}>
          {t("clearFilters")}
        </Button>
      ) : null}
    </div>
  );
}

function EntityRow({ item }: { item: GraphEntitySearchItem }) {
  const t = useTranslations("graphExplorer");
  return (
    <tr className="hover:bg-app-subtle">
      <PlainCell className="w-full">
        <EntityLink entityId={item.entity_id} name={item.canonical_name} />
        {item.aliases.length > 0 ? (
          <p className="mt-0.5 text-xs">
            <bdi>{item.aliases.slice(0, 3).join(", ")}</bdi>
          </p>
        ) : null}
      </PlainCell>
      <PlainCell className="whitespace-nowrap">
        {entityTypeLabel(item.entity_type, t)}
      </PlainCell>
      <PlainCell className={FROM_SM}>
        {formatConfidence(item.confidence)}
      </PlainCell>
      <PlainCell className={FROM_LG}>{item.evidence_count}</PlainCell>
      <PlainCell className={FROM_LG}>{item.related_document_count}</PlainCell>
      <PlainCell className={FROM_SM}>
        {item.last_updated_at ? (
          <RelativeDate value={item.last_updated_at} />
        ) : (
          "-"
        )}
      </PlainCell>
    </tr>
  );
}

/** Search in the entities of the graph. */
export function GraphEntitiesTab({
  stats,
}: {
  /** Numbers per type for the filter, when the graph has them. */
  stats: GraphStatsResponse | null;
}) {
  const t = useTranslations("graphExplorer");
  const ctl = useGraphFilters(NO_FILTERS);
  const { filters, page } = ctl.applied;
  const params = {
    query: filters.query.trim() || undefined,
    entity_type: filters.entityType || undefined,
    min_confidence: parseConfidence(filters.minConfidence),
    source_document_id: filters.sourceDocumentId.trim() || undefined,
    source_connector: filters.sourceConnector.trim() || undefined,
    rel_type: filters.relType.trim() || undefined,
    relationship_direction: filters.direction as GraphDirection,
    skip: page * GRAPH_PAGE_SIZE,
    limit: GRAPH_PAGE_SIZE,
  };
  const query = useQuery({
    queryKey: queryKeys.graph.entities(params),
    queryFn: () => listGraphEntities(params),
    placeholderData: (previous) => previous,
  });

  if (isForbiddenError(query.error)) {
    return (
      <ForbiddenState
        title={t("errors.restrictedTitle")}
        description={t("errors.restrictedDescription")}
        requestId={extractRequestIdFromError(query.error)}
        backHref="/dashboard"
        backLabel={t("backToDashboard")}
      />
    );
  }
  const total = query.data?.total ?? 0;
  return (
    <div className="space-y-4">
      <EntityFilterBar ctl={ctl} stats={stats} />
      {query.error ? (
        <ErrorState
          title={t("errors.unavailable")}
          description={getApiErrorMessage(query.error)}
          error={query.error}
          requestId={extractRequestIdFromError(query.error)}
          onRetry={() => void query.refetch()}
        />
      ) : !query.data ? (
        <LoadingState title={t("loading")} />
      ) : query.data.items.length === 0 ? (
        <EmptyState
          title={t("empty.title")}
          description={t("empty.description")}
          action={
            ctl.isFiltered ? (
              <Button onClick={ctl.clear}>{t("clearFilters")}</Button>
            ) : undefined
          }
        />
      ) : (
        <PlainTable
          columns={[
            { label: t("columns.entity") },
            { label: t("columns.type") },
            { label: t("columns.confidence"), className: FROM_SM },
            { label: t("columns.evidence"), className: FROM_LG },
            { label: t("columns.documents"), className: FROM_LG },
            { label: t("columns.updated"), className: FROM_SM },
          ]}
          footer={
            <GraphPager
              label={t("showingEntities", {
                shown: query.data.items.length,
                total,
              })}
              page={page}
              hasNext={(page + 1) * GRAPH_PAGE_SIZE < total}
              onPage={ctl.setPage}
            />
          }
        >
          {query.data.items.map((item) => (
            <EntityRow key={item.entity_id} item={item} />
          ))}
        </PlainTable>
      )}
    </div>
  );
}
