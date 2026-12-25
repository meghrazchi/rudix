"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { StatusText } from "@/components/documents/StatusText";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  getDocumentGraphInsights,
  type DocumentGraphInsightEntityItem,
  type DocumentGraphInsightEvidenceItem,
  type DocumentGraphInsightRunItem,
} from "@/lib/api/graph";
import { queryKeys } from "@/lib/api/query";

type GraphExtractionStatus =
  | "pending"
  | "extracting"
  | "completed"
  | "failed"
  | "skipped"
  | null
  | undefined;

type DocumentGraphInsightsPanelProps = {
  documentId: string;
  graphExtractionStatus: GraphExtractionStatus;
  canReindex: boolean;
  isReindexPending: boolean;
  onReindexGraph: () => void;
};

function formatConfidence(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value * 100)}%`;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  try {
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  } catch {
    return value;
  }
}

function isGraphUnavailableError(error: unknown): boolean {
  return isApiClientError(error) && error.status === 503;
}

function EntityTypeGroup({
  entityType,
  count,
  entities,
  documentId,
}: {
  entityType: string;
  count: number;
  entities: DocumentGraphInsightEntityItem[];
  documentId: string;
}) {
  const typeEntities = entities.filter(
    (e) => (e.entity_type ?? "Unknown") === entityType,
  );

  return (
    <div className="border-app-border border-t pt-5">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-0.5 text-xs font-semibold">
          {entityType}
        </span>
        <span className="text-app-ink-muted text-xs">{count}</span>
      </div>
      <ul className="space-y-1">
        {typeEntities.slice(0, 8).map((entity) => (
          <li
            key={entity.entity_id}
            className="flex items-center justify-between gap-2"
          >
            <Link
              href={`/graph/entities/${encodeURIComponent(entity.entity_id)}?back=${encodeURIComponent(`/documents/${documentId}`)}`}
              className="text-app-accent truncate text-xs font-semibold hover:underline"
            >
              {entity.canonical_name}
            </Link>
            <span className="text-app-ink-muted shrink-0 text-xs">
              {formatConfidence(entity.confidence)}
            </span>
          </li>
        ))}
        {typeEntities.length > 8 ? (
          <li className="text-app-ink-muted text-xs">
            +{typeEntities.length - 8} more
          </li>
        ) : null}
      </ul>
    </div>
  );
}

function EvidenceCard({
  item,
  documentId,
}: {
  item: DocumentGraphInsightEvidenceItem;
  documentId: string;
}) {
  const snippet = item.citation_text ?? item.evidence_text ?? null;
  const chunkHref = `/documents/${encodeURIComponent(documentId)}?chunk_id=${encodeURIComponent(item.chunk_id)}`;

  return (
    <div className="border-app-border bg-app-surface rounded-lg border p-3">
      <div className="text-app-ink-muted mb-1 flex flex-wrap items-center gap-2 text-xs">
        {item.page_number != null ? <span>Page {item.page_number}</span> : null}
        {item.confidence != null ? (
          <span>Confidence {formatConfidence(item.confidence)}</span>
        ) : null}
        <Link
          href={chunkHref}
          className="text-app-accent ms-auto text-xs font-semibold hover:underline"
        >
          View chunk
        </Link>
      </div>
      {snippet ? (
        <p className="border-app-accent/40 bg-app-surface text-app-ink rounded-r border-s-2 py-1 ps-2 pe-2 text-xs italic">
          {snippet.length > 280 ? `${snippet.slice(0, 280)}…` : snippet}
        </p>
      ) : (
        <p className="text-app-ink-muted text-xs">No excerpt available</p>
      )}
      {item.citation_reference ? (
        <p className="text-app-ink-muted mt-1 text-xs">
          {item.citation_reference}
        </p>
      ) : null}
    </div>
  );
}

function ExtractionRunRow({ run }: { run: DocumentGraphInsightRunItem }) {
  return (
    <div className="border-app-border flex flex-wrap items-center gap-3 border-t pt-5 text-xs">
      <StatusText
        label={run.status}
        tone={run.status === "failed" ? "danger" : "neutral"}
      />
      <span className="text-app-ink-muted">
        {formatDate(run.updated_at ?? run.created_at)}
      </span>
      {run.entity_count != null ? (
        <span className="text-app-ink-muted">{run.entity_count} entities</span>
      ) : null}
      {run.strategy ? (
        <span className="bg-app-subtle text-app-ink-muted rounded px-1.5 py-0.5 font-mono text-xs">
          {run.strategy}
        </span>
      ) : null}
      {run.error ? (
        <span
          className="text-app-danger ms-auto max-w-[180px] truncate"
          title={run.error}
        >
          {run.error}
        </span>
      ) : null}
    </div>
  );
}

export function DocumentGraphInsightsPanel({
  documentId,
  graphExtractionStatus,
  canReindex,
  isReindexPending,
  onReindexGraph,
}: DocumentGraphInsightsPanelProps) {
  const shouldFetch =
    graphExtractionStatus === "completed" || graphExtractionStatus === "failed";

  const insightsQuery = useQuery({
    queryKey: queryKeys.graph.documentInsights(documentId),
    queryFn: () => getDocumentGraphInsights(documentId),
    enabled: shouldFetch,
  });

  const graphUnavailable = isGraphUnavailableError(insightsQuery.error);

  if (!shouldFetch && !graphExtractionStatus) {
    return (
      <div className="border-app-border border-t pt-5">
        <SectionHeader />
        <p className="text-app-ink-muted mt-2 text-sm">
          Graph extraction has not been configured for this document.
        </p>
      </div>
    );
  }

  if (graphExtractionStatus === "skipped") {
    return (
      <div className="border-app-border border-t pt-5">
        <SectionHeader />
        <p className="text-app-ink-muted mt-2 text-sm">
          Graph extraction was skipped for this document. Enterprise Graph may
          not be enabled for this organization.
        </p>
      </div>
    );
  }

  if (
    graphExtractionStatus === "pending" ||
    graphExtractionStatus === "extracting"
  ) {
    return (
      <div className="border-app-border border-t pt-5">
        <SectionHeader />
        <div className="text-app-ink-muted mt-3 flex items-center gap-2 text-sm">
          <span
            className="material-symbols-outlined animate-spin text-[16px]"
            aria-hidden="true"
          >
            sync
          </span>
          {graphExtractionStatus === "extracting"
            ? "Graph extraction is in progress…"
            : "Graph extraction is queued…"}
        </div>
      </div>
    );
  }

  if (graphUnavailable) {
    return (
      <div
        data-testid="graph-insights-unavailable"
        className="border-app-border border-t pt-5"
      >
        <SectionHeader />
        <div className="border-app-warning/25 bg-app-warning-soft mt-3 rounded-md border px-3 py-2">
          <p className="text-app-warning text-sm font-semibold">
            Enterprise Graph unavailable
          </p>
          <p className="text-app-warning mt-0.5 text-xs">
            The graph database is currently offline or not configured. Document
            details continue to work normally.
          </p>
        </div>
      </div>
    );
  }

  if (insightsQuery.isLoading) {
    return (
      <div className="border-app-border border-t pt-5">
        <SectionHeader />
        <LoadingState compact title="Loading graph insights…" />
      </div>
    );
  }

  if (insightsQuery.isError && !graphUnavailable) {
    return (
      <div className="border-app-border border-t pt-5">
        <SectionHeader />
        <ErrorState
          compact
          error={insightsQuery.error}
          description={getApiErrorMessage(insightsQuery.error)}
          onRetry={() => void insightsQuery.refetch()}
        />
      </div>
    );
  }

  const data = insightsQuery.data;

  if (!data) {
    return null;
  }

  const entityTypes = Object.entries(data.entities_by_type).sort(
    ([, a], [, b]) => b - a,
  );
  const hasEntities = data.entity_count > 0;
  const hasEvidence = data.recent_evidence.length > 0;

  return (
    <div className="border-app-border border-t pt-5">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div>
          <SectionHeader />
          {graphExtractionStatus === "failed" ? (
            <p className="text-app-danger mt-1 text-xs font-semibold">
              Last extraction failed — see run history below.
            </p>
          ) : null}
        </div>
        {canReindex ? (
          <button
            type="button"
            aria-label="Re-run graph extraction"
            disabled={isReindexPending}
            onClick={onReindexGraph}
            className="border-app-border bg-app-surface text-app-ink hover:bg-app-subtle inline-flex shrink-0 items-center gap-1.5 rounded border px-2.5 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60"
          >
            <span
              aria-hidden="true"
              className="material-symbols-outlined text-[14px]"
            >
              schema
            </span>
            {isReindexPending ? "Queueing…" : "Re-run graph extraction"}
          </button>
        ) : null}
      </div>

      {/* Summary stats */}
      <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <StatCard label="Entities" value={data.entity_count} />
        <StatCard label="Relations" value={data.relation_count} />
        <StatCard
          label="Avg confidence"
          value={
            data.avg_confidence != null
              ? `${Math.round(data.avg_confidence * 100)}%`
              : "—"
          }
        />
        <StatCard
          label="Last run"
          value={data.last_run_at ? formatDate(data.last_run_at) : "—"}
          small
        />
      </div>

      {!hasEntities ? (
        <EmptyState
          compact
          title="No entities extracted"
          description={
            graphExtractionStatus === "failed"
              ? "Graph extraction failed. Re-run to retry."
              : "No entities were found in this document."
          }
        />
      ) : (
        <>
          {/* Entities by type */}
          <div className="mb-4">
            <h5 className="text-app-ink-muted mb-2 text-xs font-semibold">
              Entities by type
            </h5>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {entityTypes.map(([type, count]) => (
                <EntityTypeGroup
                  key={type}
                  entityType={type}
                  count={count}
                  entities={data.top_entities}
                  documentId={documentId}
                />
              ))}
            </div>
          </div>

          {/* Evidence snippets */}
          {hasEvidence ? (
            <div className="mb-4">
              <h5 className="text-app-ink-muted mb-2 text-xs font-semibold">
                Evidence snippets
              </h5>
              <div className="grid gap-2 sm:grid-cols-2">
                {data.recent_evidence.map((item) => (
                  <EvidenceCard
                    key={`${item.chunk_id}-${item.source_document_id}`}
                    item={item}
                    documentId={documentId}
                  />
                ))}
              </div>
            </div>
          ) : null}
        </>
      )}

      {/* Extraction run history */}
      {data.extraction_runs.length > 0 ? (
        <div>
          <h5 className="text-app-ink-muted mb-2 text-xs font-semibold">
            Extraction run history
          </h5>
          <div className="space-y-1">
            {data.extraction_runs.map((run) => (
              <ExtractionRunRow key={run.run_id} run={run} />
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function SectionHeader() {
  return (
    <h4 className="text-app-ink text-base font-semibold">Graph insights</h4>
  );
}

function StatCard({
  label,
  value,
  small = false,
}: {
  label: string;
  value: string | number;
  small?: boolean;
}) {
  return (
    <div className="border-app-border bg-app-surface rounded-md border px-3 py-2">
      <p className="text-app-ink-muted text-xs font-semibold">{label}</p>
      <p
        className={`text-app-ink mt-1 font-semibold ${small ? "text-xs" : "text-lg"}`}
      >
        {value}
      </p>
    </div>
  );
}
