"use client";

import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { DocumentExtractionDiagnosticsPanel } from "@/components/documents/DocumentExtractionDiagnosticsPanel";
import { DocumentGraphInsightsPanel } from "@/components/documents/DocumentGraphInsightsPanel";
import { DocumentLanguagePanel } from "@/components/documents/detail/DocumentLanguagePanel";
import { DocumentOcrPanels } from "@/components/documents/detail/DocumentOcrPanels";
import { RelativeDate } from "@/components/documents/RelativeDate";
import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";

// Brings its own data checks; the rest of the tab shows without it.
const DocumentChunkingDiagnosticsPanel = dynamic(
  () =>
    import("@/components/documents/DocumentChunkingDiagnosticsPanel").then(
      (module) => module.DocumentChunkingDiagnosticsPanel,
    ),
  { ssr: false },
);

/** Overview tab: errors, file summary, indexing, OCR, language, diagnostics. */
export function DocumentOverviewTab({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const {
    documentId,
    td,
    capabilities,
    setActionFeedback,
    setActionRequestId,
    reindexMutation,
    graphReindexMutation,
    graphStatus,
    selectedChunks,
    chunkingIssueCount,
    canReindex,
  } = ctl;
  const chunk = selectedChunks?.items[0];
  const facts: { label: string; value: ReactNode }[] = [
    {
      label: td("createdLabel"),
      value: <RelativeDate value={detail.created_at} />,
    },
    { label: td("embeddingModel"), value: chunk?.embedding_model ?? "-" },
    { label: td("indexVersion"), value: chunk?.index_version ?? "-" },
    ...(detail.embedding_provider_type
      ? [
          {
            label: td("embeddingProvider"),
            value: detail.embedding_provider_type,
          },
        ]
      : []),
    ...(detail.embedding_vector_dimension != null
      ? [
          {
            label: td("vectorDimension"),
            value: detail.embedding_vector_dimension,
          },
        ]
      : []),
    { label: td("documentIdLabel"), value: detail.document_id },
    { label: td("checksumLabel"), value: detail.checksum ?? "-" },
  ];
  return (
    <div className="space-y-6">
      {detail.error_message ? (
        <div className="border-app-danger text-app-ink border-s-2 ps-3 text-sm">
          <p className="font-semibold">{td("processingError")}</p>
          <p className="mt-1">{detail.error_message}</p>
          {detail.error_details ? (
            <ul className="mt-2 space-y-1 text-xs">
              <li>
                <span className="font-semibold">{td("errorStage")}</span>{" "}
                {detail.error_details.stage}
              </li>
              <li>
                <span className="font-semibold">{td("errorCode")}</span>{" "}
                {detail.error_details.code}
              </li>
              <li>
                <span className="font-semibold">{td("errorCategory")}</span>{" "}
                {detail.error_details.category}
              </li>
              <li>
                <span className="font-semibold">{td("errorRetryable")}</span>{" "}
                {detail.error_details.retryable
                  ? td("errorYes")
                  : td("errorNo")}
              </li>
              <li>
                <span className="font-semibold">{td("errorMessage")}</span>{" "}
                {detail.error_details.message}
              </li>
            </ul>
          ) : null}
        </div>
      ) : null}

      <section>
        <h3 className="text-app-ink mb-3 text-base font-semibold">
          {td("fileSummary")}
        </h3>
        <dl className="grid gap-x-8 gap-y-2 text-sm">
          {facts.map((fact) => (
            <div key={fact.label} className="flex justify-between gap-4">
              <dt className="text-app-ink-muted">{fact.label}</dt>
              <dd className="text-app-ink min-w-0 text-end break-all">
                {fact.value}
              </dd>
            </div>
          ))}
        </dl>
      </section>

      <DocumentOcrPanels ctl={ctl} detail={detail} />
      <DocumentLanguagePanel ctl={ctl} detail={detail} />

      {/* Extraction diagnostics (F237) */}
      {detail.file_type === "pdf" && detail.extraction_snapshot ? (
        <div className="border-app-border border-t pt-5">
          <h4 className="text-app-ink mb-3 text-base font-semibold">
            {td("extractionDiagnostics")}
          </h4>
          <DocumentExtractionDiagnosticsPanel
            snapshot={detail.extraction_snapshot}
          />
        </div>
      ) : null}

      <DocumentChunkingDiagnosticsPanel
        documentId={documentId}
        detail={detail}
        canReindex={canReindex}
        isReindexPending={reindexMutation.isPending}
        chunkingIssueCount={chunkingIssueCount}
        onQueueReindex={(payload, label) => {
          setActionFeedback(null);
          setActionRequestId(null);
          reindexMutation.mutate({ payload, label });
        }}
      />

      <DocumentGraphInsightsPanel
        documentId={documentId}
        graphExtractionStatus={graphStatus}
        canReindex={canReindex && capabilities.canReindex}
        isReindexPending={graphReindexMutation.isPending}
        onReindexGraph={() => {
          setActionFeedback(null);
          setActionRequestId(null);
          graphReindexMutation.mutate();
        }}
      />
    </div>
  );
}
