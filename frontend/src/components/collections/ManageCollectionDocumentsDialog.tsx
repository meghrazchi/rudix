"use client";

import { useState } from "react";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { listDocuments } from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { COLLECTION_PICKER_PAGE_SIZE } from "@/components/collections/collection-format";

type ManageCollectionDocumentsDialogProps = {
  collectionName: string;
  initialDocumentIds: string[];
  saving: boolean;
  saveError: string | null;
  onClose: () => void;
  onSave: (documentIds: string[]) => void;
};

/** Paged, searchable picker of indexed documents for a manual collection. */
export function ManageCollectionDocumentsDialog({
  collectionName,
  initialDocumentIds,
  saving,
  saveError,
  onClose,
  onSave,
}: ManageCollectionDocumentsDialogProps) {
  const tc = useTranslations("collections.page");
  const [searchQuery, setSearchQuery] = useState("");
  const [pageOffset, setPageOffset] = useState(0);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<Set<string>>(
    () => new Set(initialDocumentIds),
  );

  const documentsQuery = useQuery({
    queryKey: queryKeys.documentViews.collectionPicker(
      searchQuery.trim(),
      pageOffset,
    ),
    queryFn: () =>
      listDocuments({
        status: "indexed",
        limit: COLLECTION_PICKER_PAGE_SIZE,
        offset: pageOffset,
        search: searchQuery.trim() || undefined,
        sort_by: "updated_at",
        sort_order: "desc",
      }),
    placeholderData: (previous) => previous,
  });

  const documents = documentsQuery.data?.items ?? [];
  const totalDocuments = documentsQuery.data?.total ?? 0;
  const currentPage = Math.floor(pageOffset / COLLECTION_PICKER_PAGE_SIZE) + 1;
  const totalPages = Math.max(
    1,
    Math.ceil(totalDocuments / COLLECTION_PICKER_PAGE_SIZE),
  );
  const canGoNext = pageOffset + COLLECTION_PICKER_PAGE_SIZE < totalDocuments;
  const selectedCount = selectedDocumentIds.size;
  const selectedOnPage = documents.filter((document) =>
    selectedDocumentIds.has(document.document_id),
  );
  const allOnPageSelected =
    documents.length > 0 && selectedOnPage.length === documents.length;
  const someOnPageSelected =
    selectedOnPage.length > 0 && selectedOnPage.length < documents.length;

  function toggleDocument(documentId: string) {
    setSelectedDocumentIds((previous) => {
      const next = new Set(previous);
      if (next.has(documentId)) {
        next.delete(documentId);
      } else {
        next.add(documentId);
      }
      return next;
    });
  }

  function togglePageSelection() {
    setSelectedDocumentIds((previous) => {
      const next = new Set(previous);
      if (allOnPageSelected) {
        for (const document of documents) {
          next.delete(document.document_id);
        }
      } else {
        for (const document of documents) {
          next.add(document.document_id);
        }
      }
      return next;
    });
  }

  return (
    <Dialog
      open
      title={tc("manageDocumentsTitle")}
      description={collectionName}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{tc("cancel")}</Button>
          <Button
            variant="primary"
            disabled={saving}
            onClick={() => onSave(Array.from(selectedDocumentIds))}
          >
            {saving ? tc("saving") : tc("updateDocuments")}
          </Button>
        </>
      }
    >
      <Input
        data-overlay-autofocus="true"
        type="search"
        aria-label={tc("manageDocumentsSearchPlaceholder")}
        value={searchQuery}
        onChange={(event) => {
          setSearchQuery(event.target.value);
          setPageOffset(0);
        }}
        placeholder={tc("manageDocumentsSearchPlaceholder")}
        className="mt-1"
      />
      <p className="text-app-ink-muted mt-2 flex justify-between gap-3 text-xs">
        <span>{tc("manageDocumentsSelected", { n: selectedCount })}</span>
        <span>{tc("pageOf", { page: currentPage, total: totalPages })}</span>
      </p>

      <div className="border-app-border mt-3 border-t">
        {documentsQuery.isLoading ? (
          <LoadingState compact title={tc("loadingDocuments")} />
        ) : documentsQuery.isError ? (
          <ErrorState
            compact
            error={documentsQuery.error}
            description={getApiErrorMessage(documentsQuery.error)}
            onRetry={() => void documentsQuery.refetch()}
          />
        ) : documents.length === 0 ? (
          <EmptyState
            compact
            title={tc("noDocumentsTitle")}
            description={tc("manageDocumentsNoMatch")}
          />
        ) : (
          <ul className="divide-app-border divide-y">
            <li className="py-2.5">
              <Checkbox
                label={tc("selectAllOnPage")}
                checked={allOnPageSelected}
                ref={(input) => {
                  if (input) input.indeterminate = someOnPageSelected;
                }}
                onChange={togglePageSelection}
              />
            </li>
            {documents.map((document) => (
              <li key={document.document_id} className="py-2.5">
                <Checkbox
                  label={document.filename}
                  description={
                    document.source_provider_label ??
                    tc("documentSourceFallback")
                  }
                  checked={selectedDocumentIds.has(document.document_id)}
                  onChange={() => toggleDocument(document.document_id)}
                />
              </li>
            ))}
          </ul>
        )}
      </div>

      {totalDocuments > COLLECTION_PICKER_PAGE_SIZE ? (
        <div className="mt-3 flex items-center justify-between gap-3">
          <Button
            size="sm"
            disabled={pageOffset === 0}
            onClick={() =>
              setPageOffset((previous) =>
                Math.max(0, previous - COLLECTION_PICKER_PAGE_SIZE),
              )
            }
          >
            {tc("previousDocs")}
          </Button>
          <span className="text-app-ink-muted text-xs">
            {tc("docsShowing", {
              shown: documents.length,
              total: totalDocuments,
            })}
          </span>
          <Button
            size="sm"
            disabled={!canGoNext}
            onClick={() =>
              setPageOffset(
                (previous) => previous + COLLECTION_PICKER_PAGE_SIZE,
              )
            }
          >
            {tc("nextDocs")}
          </Button>
        </div>
      ) : null}

      {saveError ? (
        <p role="alert" className="text-app-danger mt-3">
          {saveError}
        </p>
      ) : null}
    </Dialog>
  );
}
