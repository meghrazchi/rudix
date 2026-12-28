import Link from "next/link";
import { useTranslations } from "next-intl";

import { ScopeConnectorSection } from "@/components/chat/ScopeConnectorSection";
import { formatDate } from "@/components/chat/chat-format";
import { CONTEXT_MODAL_PAGE_SIZE } from "@/components/chat/chat-types";
import type { ChatScopeController } from "@/components/chat/hooks/useChatScope";
import type { ContextModalController } from "@/components/chat/hooks/useContextModal";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";
import type { DocumentListItemResponse } from "@/lib/api/documents";

/** Context scope picker modal: collections, connector sources, documents. */
export function ScopeControls({
  scope,
  contextModal,
}: {
  scope: ChatScopeController;
  contextModal: ContextModalController;
}) {
  const tc = useTranslations("chat.page");
  const tCommon = useTranslations("common");
  const {
    collectionsListQuery,
    collectionsSearch,
    collections,
    selectedCollectionIds,
    toggleCollection,
    filteredSelectedDocumentIds,
    toggleDocument,
    scopeMode,
    hasConnectorScopeSelection,
    contextScopeItemCount,
  } = scope;
  const {
    contextModalRef,
    contextSearchQuery,
    setContextSearchQuery,
    setContextPage,
    isContextModalOpen,
    setIsContextModalOpen,
    contextModalQuery,
    contextModalTotal,
    contextPageCount,
    boundedContextPage,
    contextPageStartIndex,
    contextPageEndIndex,
  } = contextModal;

  if (!isContextModalOpen) {
    return null;
  }

  return (
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        ref={contextModalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="chat-context-modal-title"
        className="border-app-border bg-app-surface max-h-[85vh] w-full max-w-3xl overflow-hidden rounded-xl border shadow-lg"
      >
        <div className="border-app-border flex items-center justify-between border-b px-4 py-3">
          <div>
            <h2
              id="chat-context-modal-title"
              className="text-app-ink-muted text-sm font-semibold"
            >
              {tc("contextModalTitle")}
            </h2>
            <p className="text-app-ink-muted mt-1 text-xs">
              {tc("contextModalSubtitle")}
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setIsContextModalOpen(false);
              setContextSearchQuery("");
              setContextPage(1);
            }}
            className="border-app-border text-app-accent hover:bg-app-subtle rounded-lg border px-2 py-1 text-xs font-semibold"
          >
            {tc("close")}
          </button>
        </div>
        <div className="border-app-border border-b px-4 py-3">
          <div className="relative">
            <span
              className="material-symbols-outlined text-app-ink-muted pointer-events-none absolute start-2 top-1/2 -translate-y-1/2 text-[18px]"
              aria-hidden="true"
            >
              search
            </span>
            <input
              type="text"
              value={contextSearchQuery}
              onChange={(event) => {
                setContextSearchQuery(event.target.value);
                setContextPage(1);
              }}
              placeholder={tc("contextSearchPlaceholder")}
              className="border-app-border-control bg-app-surface text-app-ink ring-app-accent/20 h-10 w-full rounded-lg border ps-8 pe-3 text-sm outline-none focus:ring"
            />
          </div>
        </div>
        <div className="hide-scrollbar max-h-[52vh] overflow-y-auto px-4 py-3">
          <div className="border-app-border bg-app-surface mb-4 rounded-lg border p-3">
            <div className="mb-2 flex items-center justify-between gap-2">
              <div>
                <p className="text-app-ink text-xs font-semibold">
                  {tc("collectionsTitle")}
                </p>
                <p className="text-app-ink-muted text-xs">
                  {tc("collectionsSubtitle")}
                </p>
              </div>
              <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-1 text-xs font-semibold">
                {tc("numSelected", { n: selectedCollectionIds.length })}
              </span>
            </div>
            <PickerSearchInput
              className="mb-2"
              value={collectionsSearch.search}
              onChange={collectionsSearch.setSearch}
              placeholder={tCommon("search")}
              ariaLabel={`${tCommon("search")}: ${tc("collectionsTitle")}`}
            />
            {collectionsListQuery.isLoading ? (
              <LoadingState compact title={tc("loadingCollections")} />
            ) : collectionsListQuery.isError ? (
              <ErrorState
                compact
                error={collectionsListQuery.error}
                description={getApiErrorMessage(collectionsListQuery.error)}
                onRetry={() => {
                  void collectionsListQuery.refetch();
                }}
              />
            ) : collections.length === 0 ? (
              <p className="text-app-ink-muted text-xs">
                {tc("noCollections")}
              </p>
            ) : (
              <div className="space-y-2">
                {collections.map((collection) => {
                  const collectionSelected = selectedCollectionIds.includes(
                    collection.collection_id,
                  );
                  return (
                    <button
                      key={collection.collection_id}
                      type="button"
                      onClick={() => toggleCollection(collection.collection_id)}
                      className={`flex w-full items-start justify-between gap-3 rounded-lg border px-3 py-2 text-start transition-colors ${
                        collectionSelected
                          ? "border-app-accent bg-app-subtle"
                          : "border-app-border bg-app-surface hover:bg-app-subtle"
                      }`}
                    >
                      <span className="min-w-0">
                        <span className="text-app-ink block truncate text-sm font-semibold">
                          {collection.name}
                        </span>
                        <span className="text-app-ink-muted block text-xs">
                          {collection.description ?? tc("collectionScopeHint")}
                        </span>
                      </span>
                      <span
                        className={`rounded-md px-2 py-1 text-xs font-semibold ${
                          collectionSelected
                            ? "bg-app-accent-soft text-app-accent"
                            : "bg-app-subtle text-app-ink-muted"
                        }`}
                      >
                        {collectionSelected
                          ? tc("collectionSelected")
                          : tc("collectionSelect")}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
            {!collectionsListQuery.isLoading &&
            !collectionsListQuery.isError ? (
              <LoadMoreFooter
                shown={collections.length}
                total={collectionsSearch.total}
                hasMore={collectionsSearch.hasMore}
                isLoadingMore={collectionsSearch.isLoadingMore}
                onLoadMore={collectionsSearch.loadMore}
                searchHint
              />
            ) : null}
          </div>

          <ScopeConnectorSection scope={scope} />

          {contextModalQuery.isLoading ? (
            <LoadingState compact title={tc("loadingDocuments")} />
          ) : contextModalQuery.isError ? (
            <ErrorState
              compact
              error={contextModalQuery.error}
              description={getApiErrorMessage(contextModalQuery.error)}
              onRetry={() => {
                void contextModalQuery.refetch();
              }}
            />
          ) : contextModalQuery.data?.items.length === 0 &&
            !contextSearchQuery.trim() ? (
            <EmptyState
              compact
              title={tc("noDocumentsAvailable")}
              action={
                <Link
                  href="/documents"
                  className="text-app-accent text-sm font-semibold hover:underline"
                >
                  {tc("goToDocuments")}
                </Link>
              }
            />
          ) : contextModalQuery.data?.items.length === 0 ? (
            <EmptyState
              compact
              title={tc("noDocumentsMatch")}
              description={tc("noDocumentsMatchHint")}
            />
          ) : (
            <ul className="space-y-2">
              {(contextModalQuery.data?.items ?? []).map((document) => (
                <DocumentSelectorItem
                  key={document.document_id}
                  document={document}
                  checked={filteredSelectedDocumentIds.includes(
                    document.document_id,
                  )}
                  onToggle={() => toggleDocument(document.document_id)}
                  chunksMeta={tc("documentChunks", {
                    count: document.chunk_count,
                    date: formatDate(document.updated_at),
                  })}
                />
              ))}
            </ul>
          )}
        </div>
        {contextModalTotal > CONTEXT_MODAL_PAGE_SIZE ? (
          <div className="border-app-border text-app-ink-muted flex items-center justify-between border-t px-4 py-3 text-xs">
            <p>
              {tc("contextShowingRange", {
                start: contextPageStartIndex,
                end: contextPageEndIndex,
                total: contextModalTotal,
              })}
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setContextPage((previous) => Math.max(1, previous - 1));
                }}
                disabled={
                  boundedContextPage <= 1 || contextModalQuery.isFetching
                }
                className="border-app-border text-app-accent hover:bg-app-subtle rounded border px-2 py-1 font-semibold disabled:cursor-not-allowed disabled:opacity-60"
              >
                {tc("previous")}
              </button>
              <span className="text-app-ink font-mono text-xs">
                {tc("contextPageOf", {
                  page: boundedContextPage,
                  total: contextPageCount,
                })}
              </span>
              <button
                type="button"
                onClick={() => {
                  setContextPage((previous) =>
                    Math.min(contextPageCount, previous + 1),
                  );
                }}
                disabled={
                  boundedContextPage >= contextPageCount ||
                  contextModalQuery.isFetching
                }
                className="border-app-border text-app-accent hover:bg-app-subtle rounded border px-2 py-1 font-semibold disabled:cursor-not-allowed disabled:opacity-60"
              >
                {tc("next")}
              </button>
            </div>
          </div>
        ) : null}
        <div className="border-app-border bg-app-surface flex items-center justify-between border-t px-4 py-3">
          {scopeMode === "collection" ? (
            selectedCollectionIds.length > 0 ? (
              <p className="text-app-ink-muted text-xs">
                {tc("collectionsSelected", {
                  n: selectedCollectionIds.length,
                })}
              </p>
            ) : (
              <span className="border-app-border bg-app-accent-soft text-app-accent inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-semibold">
                <span
                  className="material-symbols-outlined text-[14px]"
                  aria-hidden="true"
                >
                  folder_open
                </span>
                {tc("selectCollections")}
              </span>
            )
          ) : scopeMode === "connectors" ? (
            hasConnectorScopeSelection ? (
              <p className="text-app-ink-muted text-xs">
                {tc("connectorSourcesSelected", {
                  count: contextScopeItemCount,
                })}
              </p>
            ) : (
              <span className="border-app-border bg-app-accent-soft text-app-accent inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-semibold">
                <span
                  className="material-symbols-outlined text-[14px]"
                  aria-hidden="true"
                >
                  hub
                </span>
                {tc("selectConnectorSources")}
              </span>
            )
          ) : filteredSelectedDocumentIds.length > 0 ? (
            <p className="text-app-ink-muted text-xs">
              {tc("documentsSelected", {
                count: filteredSelectedDocumentIds.length,
              })}
            </p>
          ) : (
            <span className="border-app-border bg-app-accent-soft text-app-accent inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-semibold">
              <span
                className="material-symbols-outlined text-[14px]"
                aria-hidden="true"
              >
                check_circle
              </span>
              {tc("allFilesIncluded", { count: contextScopeItemCount })}
            </span>
          )}
          <button
            type="button"
            onClick={() => {
              setIsContextModalOpen(false);
              setContextSearchQuery("");
              setContextPage(1);
            }}
            className="bg-app-accent text-app-on-accent hover:bg-app-accent-hover rounded-lg px-3 py-2 text-sm font-semibold"
          >
            {tc("done")}
          </button>
        </div>
      </div>
    </div>
  );
}

function DocumentSelectorItem({
  document,
  checked,
  onToggle,
  chunksMeta,
}: {
  document: DocumentListItemResponse;
  checked: boolean;
  onToggle: () => void;
  chunksMeta: string;
}) {
  return (
    <li>
      <label className="border-app-border bg-app-surface text-app-ink hover:border-app-border-control hover:bg-app-surface flex cursor-pointer items-start gap-2 rounded-lg border p-3 text-sm transition">
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          className="accent-app-accent mt-0.5"
        />
        <span className="min-w-0">
          <span className="block truncate font-semibold">
            {document.filename}
          </span>
          <span className="text-app-ink-muted mt-1 block text-xs">
            {chunksMeta}
          </span>
        </span>
      </label>
    </li>
  );
}
