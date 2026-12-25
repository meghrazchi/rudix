"use client";

import { ArrowLeft, ArrowRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import type {
  GraphEntityDetailResponse,
  GraphRelationItem,
} from "@/lib/api/graph";

import { formatConfidence, type GraphDirection } from "./graph-format";
import { EntityLink, FROM_SM, GraphCell, GraphTable } from "./GraphTable";

export type RelationFilters = { relType: string; direction: GraphDirection };

function evidenceText(relation: GraphRelationItem): string | null {
  const text = relation.properties["evidence_text"];
  return typeof text === "string" && text.trim() ? text : null;
}

/** The entity's relationships, each with the other side and its evidence. */
export function GraphEntityRelations({
  detail,
  filters,
  onFilter,
}: {
  detail: GraphEntityDetailResponse;
  filters: RelationFilters;
  onFilter: (filters: RelationFilters) => void;
}) {
  const t = useTranslations("graphExplorer");
  const names = new Map(
    detail.connected_entities.map((item) => [
      item.entity_id,
      item.canonical_name,
    ]),
  );
  const relations = detail.relationships ?? [];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="w-full sm:w-64">
          <Input
            type="search"
            aria-label={t("filters.relationshipType")}
            value={filters.relType}
            onChange={(event) =>
              onFilter({ ...filters, relType: event.target.value })
            }
            placeholder={t("filters.relationshipType")}
          />
        </div>
        <div className="w-44">
          <Field hideLabel label={t("filters.relationshipDirection")}>
            <Select
              value={filters.direction}
              onChange={(event) =>
                onFilter({
                  ...filters,
                  direction: event.target.value as GraphDirection,
                })
              }
            >
              <option value="both">{t("directions.both")}</option>
              <option value="out">{t("directions.out")}</option>
              <option value="in">{t("directions.in")}</option>
            </Select>
          </Field>
        </div>
      </div>
      {relations.length === 0 ? (
        <EmptyState
          compact
          title={t("entity.empty.relationships")}
          description={t("entity.empty.relationshipsHint")}
        />
      ) : (
        <GraphTable
          columns={[
            { label: t("columns.relation") },
            { label: t("columns.entity") },
            { label: t("columns.confidence"), className: FROM_SM },
            { label: t("columns.status"), className: FROM_SM },
          ]}
        >
          {relations.map((relation) => {
            const isOutgoing =
              relation.from_entity_id === detail.entity.entity_id;
            const otherId = isOutgoing
              ? relation.to_entity_id
              : relation.from_entity_id;
            const evidence = evidenceText(relation);
            const Arrow = isOutgoing ? ArrowRight : ArrowLeft;
            return (
              <tr
                key={
                  relation.relation_id ??
                  `${relation.from_entity_id}-${relation.rel_type}-${relation.to_entity_id}`
                }
              >
                <GraphCell>
                  <span className="text-app-ink flex items-center gap-2">
                    <Arrow
                      role="img"
                      aria-label={t(
                        isOutgoing ? "directions.out" : "directions.in",
                      )}
                      className="text-app-ink-subtle h-4 w-4 shrink-0 rtl:-scale-x-100"
                    />
                    {relation.rel_type}
                  </span>
                </GraphCell>
                <GraphCell className="w-full">
                  <EntityLink entityId={otherId} name={names.get(otherId)} />
                  {evidence ? (
                    <p className="mt-0.5 text-xs">
                      <bdi>{evidence}</bdi>
                    </p>
                  ) : null}
                </GraphCell>
                <GraphCell className={FROM_SM}>
                  {formatConfidence(relation.confidence)}
                </GraphCell>
                <GraphCell className={FROM_SM}>
                  {relation.status ?? "-"}
                </GraphCell>
              </tr>
            );
          })}
        </GraphTable>
      )}
    </div>
  );
}
