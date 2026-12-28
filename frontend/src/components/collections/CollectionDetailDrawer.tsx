"use client";

import { MessageSquare } from "lucide-react";

import { type CollectionCapabilities } from "@/components/collections/collection-format";
import { CollectionDrawerDocuments } from "@/components/collections/CollectionDrawerDocuments";
import { CollectionDrawerOverview } from "@/components/collections/CollectionDrawerOverview";
import { ManageCollectionDocumentsDialog } from "@/components/collections/ManageCollectionDocumentsDialog";
import { useCollectionDetailDrawer } from "@/components/collections/useCollectionDetailDrawer";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import type { CollectionDetailResponse } from "@/lib/api/collections";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

/** Side drawer with a collection's metadata, policy, and documents. */
export function CollectionDetailDrawer({
  collectionId,
  capabilities,
  isCovered = false,
  onClose,
  onEdit,
}: {
  collectionId: string;
  capabilities: CollectionCapabilities;
  /** A dialog of the page lies over the drawer and gets Escape instead. */
  isCovered?: boolean;
  onClose: () => void;
  onEdit: (collection: CollectionDetailResponse) => void;
}) {
  const ctl = useCollectionDetailDrawer(collectionId);
  const { tc, detailQuery, detail, pendingRemoval } = ctl;
  const hasDialog =
    isCovered || ctl.isDocumentPickerOpen || pendingRemoval !== null;

  return (
    <>
      <Drawer
        open
        size="lg"
        title={detail?.name ?? tc("drawerFallbackTitle")}
        description={detail?.description}
        onClose={() => {
          if (!hasDialog) onClose();
        }}
        footer={
          detail ? (
            <>
              {capabilities.canEdit ? (
                <Button onClick={() => onEdit(detail)}>
                  {tc("drawerEdit")}
                </Button>
              ) : null}
              <Button
                variant="primary"
                icon={<MessageSquare aria-hidden="true" className="h-4 w-4" />}
                href={`/chat?collection_id=${encodeURIComponent(collectionId)}`}
              >
                {tc("askInChat")}
              </Button>
            </>
          ) : null
        }
      >
        {detailQuery.isLoading ? (
          <LoadingState title={tc("loadingCollection")} />
        ) : detailQuery.isError ? (
          isForbiddenError(detailQuery.error) ? (
            <ForbiddenState
              compact
              title={tc("drawerDeniedTitle")}
              description={tc("drawerDeniedDesc")}
              requestId={extractRequestIdFromError(detailQuery.error)}
            />
          ) : (
            <ErrorState
              compact
              error={detailQuery.error}
              description={getApiErrorMessage(detailQuery.error)}
              onRetry={() => void detailQuery.refetch()}
            />
          )
        ) : detail ? (
          <div className="space-y-6">
            <CollectionDrawerOverview
              ctl={ctl}
              detail={detail}
              capabilities={capabilities}
            />
            <CollectionDrawerDocuments
              ctl={ctl}
              detail={detail}
              capabilities={capabilities}
            />
          </div>
        ) : null}
      </Drawer>

      {ctl.isDocumentPickerOpen && detail ? (
        <ManageCollectionDocumentsDialog
          key={`${detail.collection_id}:${ctl.existingDocumentIds.join(",")}`}
          collectionName={detail.name}
          initialDocumentIds={ctl.existingDocumentIds}
          saving={ctl.manageDocumentsMutation.isPending}
          saveError={ctl.documentSaveError}
          onClose={() => {
            ctl.setIsDocumentPickerOpen(false);
            ctl.setDocumentSaveError(null);
          }}
          onSave={(documentIds) =>
            ctl.manageDocumentsMutation.mutate(documentIds)
          }
        />
      ) : null}
      {pendingRemoval ? (
        <ConfirmDialog
          open
          title={tc("removeDocTitle")}
          description={tc("removeDocConfirm", {
            filename: pendingRemoval.filename,
          })}
          confirmLabel={tc("removeAriaLabel")}
          onClose={() => ctl.setPendingRemoval(null)}
          onConfirm={() => {
            ctl.setPendingRemoval(null);
            ctl.removeDocMutation.mutate(pendingRemoval.document_id);
          }}
        />
      ) : null}
    </>
  );
}
