"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  RelationGraphView,
  relationReasonLabel,
} from "@/components/documents/detail/RelationGraphView";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  getDocumentRelationGraph,
  getDocumentRelations,
  type RelatedDocumentItem,
} from "@/lib/api/document-relations";
import { isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError } from "@/lib/forbidden";

export const RELATIONS_PAGE_SIZE = 20;

type Translate = ReturnType<typeof useTranslations>;

/** Items of all relation groups, regrouped by reason code (first-seen order). */
export function groupByReason(
  items: RelatedDocumentItem[],
): [string, RelatedDocumentItem[]][] {
  const groups = new Map<string, RelatedDocumentItem[]>();
  for (const item of items) {
    const list = groups.get(item.reason) ?? [];
    list.push(item);
    groups.set(item.reason, list);
  }
  return [...groups.entries()];
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function evidenceParts(item: RelatedDocumentItem, t: Translate): string[] {
  const evidence = item.evidence;
  const parts: string[] = [];
  if (evidence.page_number != null) {
    parts.push(t("evidence.page", { page: evidence.page_number }));
  }
  if (evidence.similarity != null) {
    parts.push(
      t("evidence.similarity", { value: percent(evidence.similarity) }),
    );
  }
  if (evidence.overlap != null) {
    parts.push(t("evidence.overlap", { value: percent(evidence.overlap) }));
  }
  if (evidence.entity_count != null) {
    parts.push(t("evidence.entities", { count: evidence.entity_count }));
  }
  if (evidence.count != null) {
    parts.push(t("evidence.coCited", { count: evidence.count }));
  }
  parts.push(t("evidence.confidence", { value: percent(item.confidence) }));
  return parts;
}

/** Loading, forbidden, unavailable and error states of a relation query. */
function QueryState({
  isLoading,
  error,
  onRetry,
  t,
}: {
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
  t: Translate;
}) {
  if (isLoading) {
    return <LoadingState compact title={t("loading")} />;
  }
  if (isApiClientError(error) && error.status === 403) {
    return (
      <ForbiddenState
        compact
        title={t("forbiddenTitle")}
        description={t("forbiddenDescription")}
        requestId={extractRequestIdFromError(error)}
      />
    );
  }
  if (isApiClientError(error) && error.status === 503) {
    return (
      <EmptyState
        compact
        title={t("unavailableTitle")}
        description={t("unavailableDescription")}
      />
    );
  }
  return <ErrorState compact error={error} onRetry={onRetry} />;
}

function RelatedRow({ item, t }: { item: RelatedDocumentItem; t: Translate }) {
  const anchor = item.evidence.anchor;
  return (
    <li className="rounded-lg border border-[#e9e6f5] bg-white px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <Link
          href={`/documents/${encodeURIComponent(item.document.document_id)}`}
          className="text-sm font-semibold text-[#3525cd] hover:underline"
        >
          {item.document.filename}
        </Link>
        {item.document.file_type ? (
          <span className="rounded bg-[#f0ecf9] px-1.5 py-0.5 text-[10px] font-bold text-[#5d58a8] uppercase">
            {item.document.file_type}
          </span>
        ) : null}
      </div>
      {anchor ? (
        <p className="mt-1 text-xs text-[#4f4a66] italic">“{anchor}”</p>
      ) : null}
      <p className="mt-1 text-[11px] text-[#69637f]">
        {evidenceParts(item, t).join(" · ")}
      </p>
    </li>
  );
}

/**
 * "Related documents" tab of the document page (R14-09): documents related in the
 * relationship graph, grouped by reason, and a small graph view. Only documents the
 * caller may open are returned by the API.
 */
export function DocumentRelationsTab({ documentId }: { documentId: string }) {
  const t = useTranslations("documents.relations");
  const [view, setView] = useState<"list" | "graph">("list");
  const [offset, setOffset] = useState(0);
  const [depth, setDepth] = useState<1 | 2>(1);

  const relationsQuery = useQuery({
    queryKey: queryKeys.documents.relations(documentId, {
      offset,
      limit: RELATIONS_PAGE_SIZE,
    }),
    queryFn: () =>
      getDocumentRelations(documentId, { limit: RELATIONS_PAGE_SIZE, offset }),
    enabled: view === "list",
  });
  const graphQuery = useQuery({
    queryKey: queryKeys.documents.relationGraph(documentId, depth),
    queryFn: () => getDocumentRelationGraph(documentId, { depth }),
    enabled: view === "graph",
  });

  const data = relationsQuery.data;
  const items = data ? data.groups.flatMap((group) => group.items) : [];

  return (
    <section className="space-y-3" data-testid="document-relations">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold tracking-wide text-[#6a6780] uppercase">
            {t("title")}
          </h3>
          <p className="text-xs text-[#69637f]">{t("description")}</p>
        </div>
        <div role="group" aria-label={t("viewLabel")} className="flex gap-1">
          {(["list", "graph"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={view === mode}
              onClick={() => setView(mode)}
              className={`rounded-md px-3 py-1 text-xs font-semibold ${
                view === mode
                  ? "bg-[#3525cd] text-white"
                  : "border border-[#d7d4e8] text-[#4f4a66]"
              }`}
            >
              {mode === "list" ? t("viewList") : t("viewGraph")}
            </button>
          ))}
        </div>
      </div>

      {view === "list" ? (
        relationsQuery.isError || !data ? (
          <QueryState
            isLoading={!relationsQuery.isError}
            error={relationsQuery.error}
            onRetry={() => void relationsQuery.refetch()}
            t={t}
          />
        ) : items.length === 0 ? (
          <EmptyState
            compact
            title={t("emptyTitle")}
            description={t("emptyDescription")}
          />
        ) : (
          <div className="space-y-4">
            {groupByReason(items).map(([reason, rows]) => (
              <div key={reason} className="space-y-2">
                <h4 className="text-xs font-bold text-[#2f2a46]">
                  {relationReasonLabel(t, reason)}{" "}
                  <span className="font-normal text-[#69637f]">
                    ({rows.length})
                  </span>
                </h4>
                <ul className="space-y-2">
                  {rows.map((item) => (
                    <RelatedRow key={item.relation_id} item={item} t={t} />
                  ))}
                </ul>
              </div>
            ))}
            {offset > 0 || data.has_more ? (
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  disabled={offset === 0}
                  onClick={() =>
                    setOffset(Math.max(0, offset - RELATIONS_PAGE_SIZE))
                  }
                  className="rounded-md border border-[#d7d4e8] px-3 py-1 text-xs font-semibold text-[#4f4a66] disabled:opacity-50"
                >
                  {t("previous")}
                </button>
                <button
                  type="button"
                  disabled={!data.has_more}
                  onClick={() => setOffset(offset + RELATIONS_PAGE_SIZE)}
                  className="rounded-md border border-[#d7d4e8] px-3 py-1 text-xs font-semibold text-[#4f4a66] disabled:opacity-50"
                >
                  {t("next")}
                </button>
              </div>
            ) : null}
          </div>
        )
      ) : (
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-xs text-[#4f4a66]">
            {t("depthLabel")}
            <select
              value={depth}
              onChange={(event) => setDepth(event.target.value === "2" ? 2 : 1)}
              className="rounded border border-[#d7d4e8] px-2 py-1 text-xs"
            >
              <option value="1">{t("depthOne")}</option>
              <option value="2">{t("depthTwo")}</option>
            </select>
          </label>
          {graphQuery.isError || !graphQuery.data ? (
            <QueryState
              isLoading={!graphQuery.isError}
              error={graphQuery.error}
              onRetry={() => void graphQuery.refetch()}
              t={t}
            />
          ) : graphQuery.data.edges.length === 0 ? (
            <EmptyState
              compact
              title={t("emptyTitle")}
              description={t("emptyDescription")}
            />
          ) : (
            <RelationGraphView graph={graphQuery.data} />
          )}
        </div>
      )}
    </section>
  );
}
