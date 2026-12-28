"use client";

import type { ReactNode } from "react";

import {
  CHUNK_PAGE_SIZE,
  deriveDetailStatus,
  freshnessTone,
  statusTone,
} from "@/components/documents/list/documents-list-format";
import { documentHref } from "@/components/documents/list/DocumentRowMenu";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError } from "@/lib/forbidden";

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-app-ink-subtle">{label}</dt>
      <dd className="text-app-ink mt-0.5 break-words">{children}</dd>
    </div>
  );
}

function Facts({ ctl }: { ctl: DocumentsPageController }) {
  const { tp } = ctl;
  const detail = ctl.selectedDetail!;
  const status = deriveDetailStatus(detail, ctl.selectedStatus);
  const freshness = detail.review_status ?? "current";
  const freshnessLabel =
    ctl.freshnessFilterOptions.find((option) => option.value === freshness)
      ?.label ?? freshness;
  const freshnessProblem =
    freshnessTone(freshness) !== "neutral" || freshness === "archived";
  return (
    <div className="space-y-4">
      {freshnessProblem ? (
        <p className="text-app-ink">
          {tp("freshnessWarning", { status: freshnessLabel })}
        </p>
      ) : null}
      {detail.error_message ? (
        <p className="text-app-danger">{detail.error_message}</p>
      ) : null}
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
        <Fact label={tp("tableStatus")}>
          <StatusText
            label={
              ctl.statusFilterOptions.find((option) => option.value === status)
                ?.label ?? status
            }
            tone={statusTone(status)}
          />
        </Fact>
        <Fact label={tp("freshnessLabel")}>
          <StatusText label={freshnessLabel} tone={freshnessTone(freshness)} />
        </Fact>
        <Fact label={tp("tableType")}>{detail.file_type.toUpperCase()}</Fact>
        <Fact label={tp("tablePages")}>{detail.page_count ?? "-"}</Fact>
        <Fact label={tp("tableChunks")}>{detail.chunk_count}</Fact>
        <Fact label={tp("tableCreated")}>
          <RelativeDate value={detail.created_at} />
        </Fact>
        <Fact label={tp("tableUpdated")}>
          <RelativeDate value={detail.updated_at} />
        </Fact>
        <div className="col-span-2">
          <Fact label={tp("metricChecksum")}>
            <span className="font-mono text-xs break-all">
              {detail.checksum ?? "-"}
            </span>
          </Fact>
        </div>
      </dl>
    </div>
  );
}

function Chunks({ ctl }: { ctl: DocumentsPageController }) {
  const { tp, chunksQuery, selectedChunks, setChunksOffset } = ctl;
  return (
    <section>
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-app-ink font-semibold">{tp("chunkPreviews")}</h3>
        {chunksQuery.isFetching ? (
          <span className="text-app-ink-muted text-xs">{tp("refreshing")}</span>
        ) : null}
      </div>
      {chunksQuery.isLoading ? (
        <LoadingState compact title={tp("loadingChunks")} />
      ) : null}
      {chunksQuery.isError ? (
        <ErrorState
          compact
          error={chunksQuery.error}
          description={getApiErrorMessage(chunksQuery.error)}
        />
      ) : null}
      {selectedChunks && selectedChunks.items.length === 0 ? (
        <EmptyState compact title={tp("noChunksYet")} />
      ) : null}
      {selectedChunks && selectedChunks.items.length > 0 ? (
        <>
          <ul className="divide-app-border divide-y">
            {selectedChunks.items.map((chunk) => (
              <li key={chunk.chunk_id} className="py-3">
                <p className="text-app-ink-muted mb-1 flex flex-wrap gap-x-3 text-xs">
                  <span>{tp("chunkIndex", { index: chunk.chunk_index })}</span>
                  <span>
                    {tp("chunkPage", { n: chunk.page_number ?? "-" })}
                  </span>
                  <span>{tp("chunkTokens", { n: chunk.token_count })}</span>
                </p>
                <p dir="auto" className="text-app-ink text-start">
                  {chunk.text_preview}
                </p>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex items-center gap-2">
            <p className="text-app-ink-muted me-auto text-xs">
              {tp("showingChunks", {
                shown: selectedChunks.items.length,
                total: selectedChunks.total,
              })}
            </p>
            <Button
              size="sm"
              disabled={!ctl.canGoPrevChunks}
              onClick={() =>
                setChunksOffset((current) =>
                  Math.max(0, current - CHUNK_PAGE_SIZE),
                )
              }
            >
              {tp("previous")}
            </Button>
            <Button
              size="sm"
              disabled={!ctl.canGoNextChunks}
              onClick={() =>
                setChunksOffset((current) => current + CHUNK_PAGE_SIZE)
              }
            >
              {tp("next")}
            </Button>
          </div>
        </>
      ) : null}
    </section>
  );
}

/** Drawer with facts and chunk previews of the inspected document. */
export function SelectedDocumentPanel({
  ctl,
}: {
  ctl: DocumentsPageController;
}) {
  const { tp, selectedDocumentId, detailQuery, statusQuery } = ctl;
  if (!selectedDocumentId) return null;
  const isError = detailQuery.isError || statusQuery.isError;
  return (
    <Drawer
      open={ctl.isInspectOpen}
      size="lg"
      title={ctl.selectedDetail?.filename ?? tp("detailTitle")}
      onClose={() => ctl.setIsInspectOpen(false)}
      footer={
        <Button href={documentHref(selectedDocumentId, ctl.currentListHref)}>
          {tp("viewDetail")}
        </Button>
      }
    >
      {detailQuery.isLoading ? (
        <LoadingState title={tp("loadingDetails")} />
      ) : null}
      {isError && ctl.detailForbidden ? (
        <ForbiddenState
          compact
          title={tp("detailAccessDenied")}
          description={tp("detailAccessDeniedDesc")}
          requestId={extractRequestIdFromError(
            detailQuery.error ?? statusQuery.error,
          )}
        />
      ) : null}
      {detailQuery.isError && !ctl.detailForbidden ? (
        <ErrorState
          error={detailQuery.error}
          description={getApiErrorMessage(detailQuery.error)}
          onRetry={() => void detailQuery.refetch()}
        />
      ) : null}
      {ctl.selectedDetail ? (
        <div className="space-y-6">
          <Facts ctl={ctl} />
          <Chunks ctl={ctl} />
        </div>
      ) : null}
    </Drawer>
  );
}
