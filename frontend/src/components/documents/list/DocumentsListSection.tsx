"use client";

import { Upload } from "lucide-react";

import { DocumentsBulkBar } from "@/components/documents/list/DocumentsBulkBar";
import { DocumentsFilterBar } from "@/components/documents/list/DocumentsFilterBar";
import { DocumentsTable } from "@/components/documents/list/DocumentsTable";
import { DocumentsTableFooter } from "@/components/documents/list/DocumentsTableFooter";
import { MAX_UPLOAD_SIZE_MB } from "@/components/documents/list/upload-batch";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { ACCEPTED_UPLOAD_TYPES_LABEL } from "@/components/documents/upload-validation";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError } from "@/lib/forbidden";

/** An empty library is the one place with a large upload area. */
function EmptyLibrary({ ctl }: { ctl: DocumentsPageController }) {
  const { tp } = ctl;
  if (!ctl.capabilities.canUpload) {
    return (
      <EmptyState
        title={tp("noDocumentsFound")}
        description={tp("roleCannotUpload")}
      />
    );
  }
  return (
    <EmptyState
      className="border-app-border-control rounded-xl border border-dashed px-6 py-20 text-center"
      title={tp("noDocumentsFound")}
      description={tp("uploadDescription", {
        types: ACCEPTED_UPLOAD_TYPES_LABEL,
        maxMb: MAX_UPLOAD_SIZE_MB,
      })}
      action={
        <Button
          variant="primary"
          icon={<Upload aria-hidden="true" className="h-4 w-4" />}
          onClick={() => ctl.setIsUploadModalOpen(true)}
        >
          {tp("uploadDocument")}
        </Button>
      }
    />
  );
}

function ListContent({ ctl }: { ctl: DocumentsPageController }) {
  const { tp, documentsQuery } = ctl;
  if (documentsQuery.isLoading) return <LoadingState title={tp("loading")} />;
  if (documentsQuery.isError) {
    return ctl.listForbidden ? (
      <ForbiddenState
        compact
        title={tp("accessDenied")}
        description={tp("accessDeniedDesc")}
        requestId={extractRequestIdFromError(documentsQuery.error)}
      />
    ) : (
      <ErrorState
        error={documentsQuery.error}
        description={getApiErrorMessage(documentsQuery.error)}
        onRetry={() => void documentsQuery.refetch()}
      />
    );
  }
  if (ctl.isLibraryEmpty) return <EmptyLibrary ctl={ctl} />;
  if (ctl.documents.length === 0) {
    return (
      <EmptyState
        title={tp("noDocumentsFound")}
        description={
          ctl.debouncedFilenameSearch
            ? tp("noDocumentsMatch", { query: ctl.debouncedFilenameSearch })
            : tp("noDocumentsForFilters")
        }
        action={
          <Button onClick={ctl.clearFilters}>{tp("clearFilters")}</Button>
        }
      />
    );
  }
  return (
    <div className="border-app-border overflow-hidden rounded-lg border">
      <DocumentsBulkBar ctl={ctl} />
      <DocumentsTable ctl={ctl} />
      <DocumentsTableFooter ctl={ctl} />
    </div>
  );
}

/** Filters, the result of the last action, and the documents. */
export function DocumentsListSection({
  ctl,
}: {
  ctl: DocumentsPageController;
}) {
  return (
    <section className="space-y-4">
      {ctl.isLibraryEmpty ? null : <DocumentsFilterBar ctl={ctl} />}
      {ctl.actionFeedback ? (
        <p role="status" className="text-app-ink text-sm">
          {ctl.actionFeedback}
          {ctl.actionRequestId ? ` (Trace ID: ${ctl.actionRequestId})` : ""}
        </p>
      ) : null}
      <ListContent ctl={ctl} />
    </section>
  );
}
