"use client";

import { CitedPassage } from "@/components/citations/CitedPassage";
import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";

/** Citation evidence callout shown when arriving from a chat citation deep-link. */
export function CitationEvidenceCallout({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const {
    td,
    highlightedChunkId,
    highlightedSnippet,
    highlightedStart,
    highlightedEnd,
    activeTab,
    setActiveTab,
    setPreviewCitationSet,
    highlightedChunk,
  } = ctl;
  if (!highlightedChunkId) {
    return null;
  }
  return (
    <div className="border-app-accent/30 bg-app-surface rounded-lg border p-4">
      <div className="mb-2 flex items-center gap-2">
        <span
          className="material-symbols-outlined text-app-accent text-[18px]"
          aria-hidden="true"
        >
          format_quote
        </span>
        <p className="text-app-accent text-xs font-semibold">
          {td("citationEvidence")}
        </p>
      </div>
      {detail ? (
        <CitedPassage
          documentId={detail.document_id}
          chunkId={highlightedChunkId}
          start={highlightedStart}
          end={highlightedEnd}
          snippet={highlightedSnippet}
        />
      ) : null}
      <p
        className="text-app-ink-muted mt-2 font-mono text-xs"
        title={td("chunkIdTitle", { id: highlightedChunkId })}
      >
        {td("chunkIdShort", {
          id: highlightedChunkId.slice(0, 16),
        })}
      </p>
      <button
        type="button"
        onClick={() => {
          if (!detail || !highlightedChunkId) return;
          setPreviewCitationSet({
            citations: [
              {
                document_id: detail.document_id,
                chunk_id: highlightedChunkId,
                filename: detail.filename,
                page_number: highlightedChunk?.page_number ?? null,
                text_snippet: highlightedSnippet ?? null,
                start_offset: highlightedStart,
                end_offset: highlightedEnd,
                score: null,
                similarity_score: null,
                rerank_score: null,
              },
            ],
            initialIndex: 0,
          });
        }}
        className="border-app-border bg-app-surface text-app-ink hover:bg-app-subtle mt-3 inline-flex items-center gap-1.5 rounded-md border px-3 py-2 text-xs font-semibold"
      >
        <span
          className="material-symbols-outlined text-[15px]"
          aria-hidden="true"
        >
          visibility
        </span>
        {td("previewCitation")}
      </button>
      {activeTab !== "chunks" ? (
        <button
          type="button"
          onClick={() => setActiveTab("chunks")}
          className="text-app-accent mt-2 text-xs font-semibold hover:underline"
        >
          {td("viewInChunks")}
        </button>
      ) : null}
    </div>
  );
}
