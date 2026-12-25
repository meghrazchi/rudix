"use client";

import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import Link from "next/link";

import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import {
  getEntityNeighbors,
  type GraphEntityDetailResponse,
  type GraphEvidenceItem,
} from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";

import { entityTypeLabel, formatConfidence } from "./graph-format";
import { EntityLink } from "./EntityLink";

const LINK_CLASS =
  "app-focus text-app-accent shrink-0 rounded font-medium hover:underline";

/** Address of a document that leads back to this entity. */
function documentHref(id: string, entityId: string, chunkId?: string): string {
  const chunk = chunkId ? `chunk_id=${encodeURIComponent(chunkId)}&` : "";
  return `/documents/${encodeURIComponent(id)}?${chunk}back=${encodeURIComponent(`/graph/entities/${entityId}`)}`;
}

/** Joins the parts that exist with a middle dot. */
function meta(...parts: (string | null | undefined | false)[]): string {
  return parts.filter(Boolean).join(" · ");
}

/** Plain list with lines between the entries, or a sentence without any. */
function PanelList({
  children,
  emptyTitle,
}: {
  children: ReactNode[];
  emptyTitle: string;
}) {
  if (children.length === 0) return <EmptyState compact title={emptyTitle} />;
  return (
    <ul className="divide-app-border border-app-border divide-y border-y text-sm">
      {children}
    </ul>
  );
}

function EvidenceItem({
  item,
  entityId,
}: {
  item: GraphEvidenceItem;
  entityId: string;
}) {
  const t = useTranslations("graphExplorer.entity");
  return (
    <li className="py-4">
      <blockquote dir="auto" className="text-app-ink max-w-3xl text-start">
        {item.citation_text ?? item.evidence_text ?? t("noExcerpt")}
      </blockquote>
      <div className="mt-1.5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <p className="text-app-ink-muted min-w-0 break-words">
          {meta(
            item.citation_reference,
            t("document", { id: item.source_document_id }),
            item.page_number !== null && t("page", { page: item.page_number }),
            item.confidence !== null &&
              t("confidence", { value: formatConfidence(item.confidence) }),
            item.source_connector,
            item.external_url,
          )}
        </p>
        <Link
          href={documentHref(item.source_document_id, entityId, item.chunk_id)}
          className={LINK_CLASS}
        >
          {t("openEvidence")}
        </Link>
      </div>
    </li>
  );
}

type PanelProps = { detail: GraphEntityDetailResponse; entityId: string };

/** The passages that prove the facts, each with a link to its place. */
export function EvidencePanel({ detail, entityId }: PanelProps) {
  const t = useTranslations("graphExplorer.entity");
  return (
    <PanelList emptyTitle={t("empty.evidence")}>
      {detail.evidence.map((item) => (
        <EvidenceItem
          key={`${item.chunk_id}-${item.source_document_id}`}
          item={item}
          entityId={entityId}
        />
      ))}
    </PanelList>
  );
}

export function DocumentsPanel({ detail, entityId }: PanelProps) {
  const t = useTranslations("graphExplorer.entity");
  return (
    <PanelList emptyTitle={t("empty.documents")}>
      {detail.connected_documents.map((document) => (
        <li
          key={document.document_id}
          className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3"
        >
          <div className="min-w-0">
            <p className="text-app-ink font-medium break-words">
              {t("document", { id: document.document_id })}
            </p>
            <p className="text-app-ink-muted mt-0.5">
              {meta(
                t("evidenceCount", { n: document.evidence_count }),
                document.page_numbers.length > 0 &&
                  t("pages", { pages: document.page_numbers.join(", ") }),
                document.source_connectors.join(", "),
              )}
            </p>
          </div>
          <Link
            href={documentHref(document.document_id, entityId)}
            className={LINK_CLASS}
          >
            {t("openDocument")}
          </Link>
        </li>
      ))}
    </PanelList>
  );
}

export function AliasesPanel({ detail, entityId }: PanelProps) {
  const t = useTranslations("graphExplorer.entity");
  return (
    <PanelList emptyTitle={t("empty.aliases")}>
      {detail.aliases.map((alias) => (
        <li key={alias.alias_id} className="py-3">
          <p dir="auto" className="text-app-ink text-start font-medium">
            {alias.alias_name}
          </p>
          <p className="text-app-ink-muted mt-0.5">
            {alias.evidence_text}{" "}
            {alias.source_document_id ? (
              <Link
                href={documentHref(alias.source_document_id, entityId)}
                className={LINK_CLASS}
              >
                {meta(
                  t("document", { id: alias.source_document_id }),
                  alias.page_number !== null &&
                    t("page", { page: alias.page_number }),
                )}
              </Link>
            ) : null}
          </p>
        </li>
      ))}
    </PanelList>
  );
}

/** Direct connections, then everything within the chosen number of steps. */
export function RelatedPanel({ detail, entityId }: PanelProps) {
  const t = useTranslations("graphExplorer");
  const [depth, setDepth] = useState(2);
  const neighbors = useQuery({
    queryKey: queryKeys.graph.neighbors(entityId, { depth }),
    queryFn: () => getEntityNeighbors(entityId, { depth, limit: 30 }),
    staleTime: 60_000,
  });
  return (
    <div className="space-y-8">
      <section className="space-y-3">
        <h2 className="text-app-ink text-base font-semibold">
          {t("entity.related.direct")}
        </h2>
        <PanelList emptyTitle={t("entity.empty.direct")}>
          {detail.connected_entities.map((related) => (
            <li key={related.entity_id} className="py-3">
              <EntityLink
                entityId={related.entity_id}
                name={related.canonical_name}
              />
              <p className="text-app-ink-muted mt-0.5">
                {meta(
                  entityTypeLabel(related.entity_type, t),
                  t("summary.relations", { n: related.relation_count }),
                )}
              </p>
            </li>
          ))}
        </PanelList>
      </section>
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-app-ink text-base font-semibold">
            {t("entity.related.nearby")}
          </h2>
          <div className="w-44">
            <Field hideLabel label={t("entity.related.depth")}>
              <Select
                value={depth}
                onChange={(event) => setDepth(Number(event.target.value))}
              >
                {[1, 2, 3].map((n) => (
                  <option key={n} value={n}>
                    {t("entity.related.depthOption", { n })}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </div>
        {neighbors.isLoading ? (
          <LoadingState compact title={t("entity.related.loading")} />
        ) : (
          <PanelList emptyTitle={t("entity.empty.nearby")}>
            {(neighbors.data ?? []).map((item) => (
              <li key={item.entity_id} className="py-3">
                <EntityLink
                  entityId={item.entity_id}
                  name={item.canonical_name}
                />
                <p className="text-app-ink-muted mt-0.5">
                  {meta(
                    entityTypeLabel(item.entity_type, t),
                    item.rel_type,
                    item.direction === "out" || item.direction === "in"
                      ? t(`directions.${item.direction}`)
                      : item.direction,
                    item.confidence !== null &&
                      t("entity.confidence", {
                        value: formatConfidence(item.confidence),
                      }),
                  )}
                </p>
              </li>
            ))}
          </PanelList>
        )}
      </section>
    </div>
  );
}
