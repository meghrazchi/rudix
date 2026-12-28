import { useTranslations } from "next-intl";

import {
  conflictBadge,
  extractionQualityBadge,
  freshnessBadge,
  ocrBadge,
  processingWarningBadge,
  tableExtractionBadge,
  trustStatusBadge,
} from "@/components/chat/trust-panel/trust-badges";
import { fmtDate, score } from "@/components/chat/trust-panel/trust-format";
import type { TrustPanelCitation } from "@/components/chat/trust-panel/trust-types";
import { SectionHeader } from "@/components/chat/trust-panel/TrustPrimitives";
import { trackFeatureEvent } from "@/lib/analytics";

export function CitationsSection({
  trustCitations,
  messageId,
  onOpenCitation,
}: {
  trustCitations: TrustPanelCitation[];
  messageId: string;
  onOpenCitation: (citation: TrustPanelCitation) => void;
}) {
  const t = useTranslations("chat.trustPanel");
  return (
    <>
      {trustCitations.length > 0 && (
        <div className="space-y-2 px-4 pt-4 md:px-6 md:pt-5">
          <SectionHeader
            icon="source"
            label={t("sources.title", { count: trustCitations.length })}
          />
          <div className="space-y-1.5">
            {trustCitations.map((citation, ci) => {
              const title =
                citation.source_title ??
                citation.filename ??
                t("unknownDocument");
              const trust = trustStatusBadge(citation.source_trust_status, t);
              const ocr = ocrBadge(
                citation.doc_ocr_quality_status,
                citation.doc_ocr_low_confidence_warning,
                t,
              );
              const conflict = conflictBadge(citation.conflict_status, t);
              const pageRef = citation.page_number
                ? t("pageShort", { page: citation.page_number })
                : (citation.source_section ?? null);
              const citExt = citation as {
                freshness_state?: string | null;
                doc_last_updated_at?: string | null;
                doc_unreviewed_warning?: boolean;
                doc_deprecated_warning?: boolean;
                doc_version_label?: string | null;
                source_last_synced_at?: string | null;
                table_low_confidence_warning?: boolean;
                doc_extraction_quality?: string | null;
                doc_extraction_warning?: boolean;
                doc_processing_warning?: boolean;
              };
              const freshness = freshnessBadge(
                citExt.freshness_state,
                citation.doc_stale_warning,
                citation.doc_expired_warning,
                citExt.doc_unreviewed_warning,
                citExt.doc_deprecated_warning,
                t,
              );
              const tableConfBadge = tableExtractionBadge(
                citExt.table_low_confidence_warning,
                t,
              );
              const extractionBadge = extractionQualityBadge(
                citExt.doc_extraction_quality,
                citExt.doc_extraction_warning,
                t,
              );
              const processingBadge = processingWarningBadge(
                citExt.doc_processing_warning,
                t,
              );
              const lastUpdated = fmtDate(citExt.doc_last_updated_at);
              const lastSynced = fmtDate(citExt.source_last_synced_at);
              const versionLabel = citExt.doc_version_label;
              return (
                <div
                  key={`tp:${citation.document_id}:${citation.chunk_id}:${ci}`}
                  className="border-app-border bg-app-surface flex items-start justify-between gap-2 rounded-lg border px-3 py-2"
                  data-freshness-state={citExt.freshness_state ?? undefined}
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-app-ink truncate text-xs font-medium">
                      {title}
                      {versionLabel ? (
                        <span className="text-app-ink-subtle ms-1 text-xs font-normal">
                          v{versionLabel}
                        </span>
                      ) : null}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {pageRef ? (
                        <span className="text-app-ink-subtle text-xs">
                          {pageRef}
                        </span>
                      ) : null}
                      {trust ? (
                        <span className={trust.cls}>{trust.label}</span>
                      ) : null}
                      {freshness ? (
                        <span
                          className={freshness.cls}
                          data-testid="freshness-state-badge"
                        >
                          {freshness.label}
                        </span>
                      ) : null}
                      {ocr ? (
                        <span className={ocr.cls}>{ocr.label}</span>
                      ) : null}
                      {tableConfBadge ? (
                        <span
                          className={tableConfBadge.cls}
                          data-testid="table-low-confidence-badge"
                        >
                          {tableConfBadge.label}
                        </span>
                      ) : null}
                      {extractionBadge ? (
                        <span
                          className={extractionBadge.cls}
                          data-testid="extraction-warning-badge"
                        >
                          {extractionBadge.label}
                        </span>
                      ) : null}
                      {processingBadge ? (
                        <span
                          className={processingBadge.cls}
                          data-testid="processing-warning-badge"
                        >
                          {processingBadge.label}
                        </span>
                      ) : null}
                      {conflict ? (
                        <span className={conflict.cls}>{conflict.label}</span>
                      ) : null}
                    </div>
                    {lastUpdated || lastSynced ? (
                      <p className="text-app-ink-subtle mt-0.5 text-xs">
                        {lastUpdated
                          ? t("sources.updated", { date: lastUpdated })
                          : null}
                        {lastUpdated && lastSynced ? " · " : null}
                        {lastSynced
                          ? t("sources.synced", { date: lastSynced })
                          : null}
                      </p>
                    ) : null}
                    {typeof citation.score === "number" ? (
                      <p className="text-app-ink-subtle mt-0.5 text-xs">
                        {t("sources.score", { score: score(citation.score) })}
                        {typeof citation.rerank_score === "number"
                          ? ` · ${t("sources.rerank", { score: score(citation.rerank_score) })}`
                          : ""}
                        {citation.is_table_chunk
                          ? ` · ${t("sources.table")}`
                          : ""}
                      </p>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    aria-label={t("sources.previewAria", { title })}
                    onClick={() => {
                      void trackFeatureEvent(
                        "feature.chat.trust_panel_citation_clicked",
                        {
                          surface: "app",
                          route: "/chat",
                          pageKey: "chat",
                          featureArea: "chat",
                          entityId: messageId,
                          source: "trust_panel",
                        },
                      );
                      onOpenCitation(citation);
                    }}
                    className="text-app-ink-subtle hover:bg-app-subtle hover:text-app-accent shrink-0 self-center rounded-md p-1 transition-colors"
                  >
                    <span
                      className="material-symbols-outlined text-[14px]"
                      aria-hidden="true"
                    >
                      open_in_new
                    </span>
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
