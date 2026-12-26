"use client";

import { FileText, X } from "lucide-react";
import Link from "next/link";

import { type CollectionCapabilities } from "@/components/collections/collection-format";
import type { CollectionDrawerController } from "@/components/collections/useCollectionDetailDrawer";
import { statusTone } from "@/components/documents/list/documents-list-format";
import { StatusText } from "@/components/documents/StatusText";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { IconButton } from "@/components/ui/IconButton";
import type { CollectionDetailResponse } from "@/lib/api/collections";
import { getApiErrorMessage } from "@/lib/api/errors";

/** Drawer document list with manage, remove, and load-more controls. */
export function CollectionDrawerDocuments({
  ctl,
  detail,
  capabilities,
}: {
  ctl: CollectionDrawerController;
  detail: CollectionDetailResponse;
  capabilities: CollectionCapabilities;
}) {
  const { tc, docsQuery, docs } = ctl;
  const canChange = capabilities.canManageDocuments && !detail.is_dynamic;
  const hasDocuments = Boolean(docs && docs.items.length > 0);
  const addButton = canChange ? (
    <Button
      size="sm"
      onClick={() => {
        ctl.setDocumentSaveError(null);
        ctl.setIsDocumentPickerOpen(true);
      }}
    >
      {tc("manageDocumentsButton")}
    </Button>
  ) : undefined;
  return (
    <section>
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-app-ink text-base font-semibold">
          {tc("tableDocuments")}{" "}
          <span className="text-app-ink-muted text-sm font-normal">
            {tc("docsTotal", { n: docs?.total ?? 0 })}
          </span>
        </h3>
        {hasDocuments ? addButton : null}
      </div>
      {ctl.actionFeedback ? (
        <p role="status" className="text-app-ink mt-2">
          {ctl.actionFeedback}
        </p>
      ) : null}

      {docsQuery.isLoading ? (
        <LoadingState compact title={tc("loadingDocuments")} />
      ) : docsQuery.isError ? (
        <ErrorState
          compact
          error={docsQuery.error}
          description={getApiErrorMessage(docsQuery.error)}
          onRetry={() => void docsQuery.refetch()}
        />
      ) : null}
      {docs && !hasDocuments ? (
        <EmptyState
          compact
          title={tc("noDocumentsTitle")}
          description={
            detail.is_dynamic ? tc("dynamicNoDocuments") : tc("noDocumentsDesc")
          }
          action={addButton}
        />
      ) : null}
      {docs && hasDocuments ? (
        <ul className="divide-app-border mt-2 divide-y">
          {docs.items.map((doc) => (
            <li
              key={doc.document_id}
              className="flex items-center gap-2.5 py-2"
            >
              <FileText
                aria-hidden="true"
                className="text-app-ink-subtle h-4 w-4 shrink-0"
              />
              <Link
                href={`/documents/${encodeURIComponent(doc.document_id)}`}
                dir="auto"
                className="app-focus text-app-ink min-w-0 flex-1 truncate rounded text-start font-medium hover:underline"
              >
                {doc.filename}
              </Link>
              <StatusText
                label={ctl.statusLabel(doc.status)}
                tone={statusTone(doc.status)}
              />
              {canChange ? (
                <IconButton
                  size="sm"
                  label={tc("removeAriaLabel")}
                  icon={<X aria-hidden="true" className="h-4 w-4" />}
                  disabled={ctl.removeDocMutation.isPending}
                  onClick={() => ctl.setPendingRemoval(doc)}
                />
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {docs && ctl.canLoadMore ? (
        <div className="flex items-center justify-between gap-3 pt-3">
          <span className="text-app-ink-muted text-xs">
            {tc("docsShowing", { shown: docs.items.length, total: docs.total })}
          </span>
          <Button
            size="sm"
            onClick={ctl.loadMoreDocs}
            disabled={ctl.isLoadingMoreDocs}
            aria-busy={ctl.isLoadingMoreDocs}
          >
            {tc("loadMoreDocs")}
          </Button>
        </div>
      ) : null}
    </section>
  );
}
