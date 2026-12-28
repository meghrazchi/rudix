"use client";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";

import {
  CHUNK_PAGE_SIZE,
  formatDate,
  noChunksMessage,
  truncateChunkPreview,
} from "@/components/documents/detail/detail-format";
import type { DocumentDetailController } from "@/components/documents/detail/useDocumentDetail";

/** Chunks tab: full-text toggle, sample search, chunk cards, and paging. */
export function DocumentChunksTab({ ctl }: { ctl: DocumentDetailController }) {
  const {
    td,
    noChunkMessages,
    highlightedChunkId,
    capabilities,
    setChunksOffset,
    includeFullText,
    setIncludeFullText,
    chunkSearchQuery,
    setChunkSearchQuery,
    highlightedChunkRef,
    chunksQuery,
    chunkStatus,
    selectedChunks,
    filteredChunks,
    canGoPrevChunks,
    canGoNextChunks,
  } = ctl;
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-app-ink text-base font-semibold">
          {td("chunkPreviewTitle")}
        </h3>
        <div className="flex items-center gap-3">
          {capabilities.canViewChunkFullText ? (
            <label className="text-app-ink-muted flex items-center gap-2 text-xs font-semibold">
              <input
                type="checkbox"
                checked={includeFullText}
                onChange={(event) => {
                  setChunksOffset(0);
                  setIncludeFullText(event.target.checked);
                }}
                className="border-app-border h-4 w-4 rounded"
              />
              {td("includeFullText")}
            </label>
          ) : null}
          {chunksQuery.isFetching ? (
            <span className="text-app-ink-muted text-xs font-semibold">
              {td("refreshing")}
            </span>
          ) : null}
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto]">
        <label className="space-y-1">
          <span className="text-app-ink text-xs font-semibold">
            {td("searchSampleChunks")}
          </span>
          <input
            value={chunkSearchQuery}
            onChange={(event) => setChunkSearchQuery(event.target.value)}
            placeholder={td("searchPlaceholder")}
            className="border-app-border-control bg-app-surface text-app-ink focus:border-app-accent focus:ring-app-accent/10 w-full rounded-lg border px-4 py-2 text-sm outline-none focus:ring-2"
          />
        </label>
        <div className="border-app-border text-app-ink border-t pt-5 text-sm">
          <p className="text-app-ink text-xs font-semibold">
            {td("searchScope")}
          </p>
          <p className="mt-1">
            {(selectedChunks?.items.length ?? 0) === 1
              ? td("loadedChunkSample", { count: 1 })
              : td("loadedChunkSamples", {
                  count: selectedChunks?.items.length ?? 0,
                })}
          </p>
        </div>
      </div>

      {chunksQuery.isLoading ? (
        <LoadingState compact title={td("loadingChunks")} />
      ) : null}

      {chunksQuery.isError ? (
        <ErrorState
          compact
          error={chunksQuery.error}
          description={getApiErrorMessage(chunksQuery.error)}
          onRetry={() => {
            void chunksQuery.refetch();
          }}
          retryLabel={td("retryChunkLoad")}
        />
      ) : null}

      {selectedChunks && selectedChunks.items.length === 0 && chunkStatus ? (
        <EmptyState
          compact
          title={noChunksMessage(chunkStatus, noChunkMessages)}
        />
      ) : null}

      {selectedChunks &&
      selectedChunks.items.length > 0 &&
      filteredChunks.length === 0 ? (
        <EmptyState
          compact
          title={td("noChunkMatch")}
          description={td("noChunkMatchDesc")}
        />
      ) : null}

      {selectedChunks && filteredChunks.length > 0 ? (
        <div className="space-y-2">
          {filteredChunks.map((chunk) => {
            const isCited = chunk.chunk_id === highlightedChunkId;
            return (
              <article
                key={chunk.chunk_id}
                ref={
                  isCited
                    ? (el) => {
                        highlightedChunkRef.current = el;
                      }
                    : undefined
                }
                className={`rounded-lg border px-3 py-3 ${
                  isCited
                    ? "border-app-accent/30 bg-app-surface ring-app-accent/20 ring-1"
                    : "border-app-border bg-app-surface"
                }`}
              >
                <div className="text-app-ink-muted mb-1 flex flex-wrap items-center gap-2 text-xs font-semibold">
                  {isCited ? (
                    <span className="bg-app-accent text-app-on-accent rounded px-1.5 py-0.5 text-xs font-semibold">
                      {td("citedLabel")}
                    </span>
                  ) : null}
                  <span>
                    {td("chunkIndex", {
                      index: chunk.chunk_index,
                    })}
                  </span>
                  <span>
                    {td("chunkPage", {
                      n: chunk.page_number ?? "-",
                    })}
                  </span>
                  <span>
                    {td("chunkTokens", {
                      n: chunk.token_count,
                    })}
                  </span>
                  <span>
                    {td("chunkModel", {
                      name: chunk.embedding_model,
                    })}
                  </span>
                  <span>
                    {td("chunkIndexVersion", {
                      version: chunk.index_version,
                    })}
                  </span>
                  <span>
                    {td("chunkCreated", {
                      date: formatDate(chunk.created_at),
                    })}
                  </span>
                </div>
                <div className="text-app-ink-muted mb-2 flex flex-wrap items-center gap-2 text-xs">
                  <span>
                    {chunk.section_path
                      ? td("chunkSection", {
                          path: chunk.section_path,
                        })
                      : td("chunkSectionNone")}
                  </span>
                  <span>·</span>
                  <span>
                    {td("chunkLanguage", {
                      lang: chunk.language ?? "-",
                    })}
                  </span>
                  <span>·</span>
                  <span>
                    {td("chunkLevel", {
                      n: chunk.chunk_level ?? 0,
                    })}
                  </span>
                  {chunk.source_start_offset != null &&
                  chunk.source_end_offset != null ? (
                    <>
                      <span>·</span>
                      <span>
                        {td("chunkOffsets", {
                          start: chunk.source_start_offset,
                          end: chunk.source_end_offset,
                        })}
                      </span>
                    </>
                  ) : null}
                </div>
                <p className="text-app-ink text-sm break-words whitespace-pre-wrap">
                  {includeFullText && chunk.text
                    ? chunk.text
                    : truncateChunkPreview(chunk.text_preview)}
                </p>
              </article>
            );
          })}
          <div className="mt-2 flex items-center justify-between gap-2">
            <p className="text-app-ink-muted text-xs">
              {td("showingChunks", {
                shown: filteredChunks.length,
                total: selectedChunks.total,
              })}
            </p>
            {!highlightedChunkId ? (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={!canGoPrevChunks}
                  onClick={() =>
                    setChunksOffset((current) =>
                      Math.max(0, current - CHUNK_PAGE_SIZE),
                    )
                  }
                  className="border-app-border text-app-ink rounded border px-3 py-1 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {td("previous")}
                </button>
                <button
                  type="button"
                  disabled={!canGoNextChunks}
                  onClick={() =>
                    setChunksOffset((current) => current + CHUNK_PAGE_SIZE)
                  }
                  className="border-app-border text-app-ink rounded border px-3 py-1 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {td("next")}
                </button>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
