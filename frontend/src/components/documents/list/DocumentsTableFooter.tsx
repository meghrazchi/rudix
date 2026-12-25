"use client";

import clsx from "clsx";

import { DOCUMENT_PAGE_SIZE } from "@/components/documents/list/documents-list-format";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { Button } from "@/components/ui/Button";

const BAR_CLASS =
  "border-app-border text-app-ink-muted flex flex-wrap items-center justify-between gap-3 border-t px-4 py-3 text-sm";

/** Page navigation under the documents table. */
export function DocumentsTableFooter({
  ctl,
}: {
  ctl: DocumentsPageController;
}) {
  const { tp, setOffset, documentsList, paginationItems } = ctl;
  if (ctl.cursorMode) {
    return (
      <LoadMoreFooter
        shown={ctl.documents.length}
        total={documentsList.total}
        hasMore={documentsList.hasMore}
        isLoadingMore={documentsList.isLoadingMore}
        onLoadMore={documentsList.loadMore}
        className={BAR_CLASS}
      />
    );
  }
  if (paginationItems.length <= 1) return null;
  return (
    <div className={BAR_CLASS}>
      <Button
        size="sm"
        disabled={!ctl.canGoPrevDocuments}
        onClick={() =>
          setOffset((current) => Math.max(0, current - DOCUMENT_PAGE_SIZE))
        }
      >
        {tp("previous")}
      </Button>
      <div className="flex items-center gap-1">
        {paginationItems.map((item, index) =>
          item === null ? (
            <span key={`ellipsis-${index}`} className="px-2">
              ...
            </span>
          ) : (
            <button
              key={item}
              type="button"
              aria-current={ctl.currentPage === item ? "page" : undefined}
              onClick={() => setOffset((item - 1) * DOCUMENT_PAGE_SIZE)}
              className={clsx(
                "app-focus min-w-8 rounded px-2 py-1",
                ctl.currentPage === item
                  ? "bg-app-accent-soft text-app-accent font-medium"
                  : "text-app-ink hover:bg-app-subtle",
              )}
            >
              {item}
            </button>
          ),
        )}
      </div>
      <Button
        size="sm"
        disabled={!ctl.canGoNextDocuments}
        onClick={() => setOffset((current) => current + DOCUMENT_PAGE_SIZE)}
      >
        {tp("next")}
      </Button>
    </div>
  );
}
