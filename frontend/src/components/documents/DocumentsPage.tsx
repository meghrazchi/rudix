"use client";

import { useTranslations } from "next-intl";

import { ACCEPTED_UPLOAD_TYPES_LABEL } from "@/components/documents/upload-validation";
import {
  AssignCollectionsDialog,
  DeleteConfirmModal,
  DocumentsUploadModal,
} from "@/components/documents/list/DocumentsPageDialogs";
import { DocumentsListSection } from "@/components/documents/list/DocumentsListSection";
import {
  DocumentsPageActions,
  DocumentsSummary,
} from "@/components/documents/list/DocumentsPageActions";
import { SelectedDocumentPanel } from "@/components/documents/list/SelectedDocumentPanel";
import { useDocumentsPage } from "@/components/documents/list/useDocumentsPage";
import { ListTemplate } from "@/components/templates/ListTemplate";

export function DocumentsPage() {
  const t = useTranslations("nav.items.documents");
  const ctl = useDocumentsPage();
  const {
    isUploadModalOpen,
    uploadFeedback,
    uploadProgress,
    isUploading,
    uploadHistory,
    cancelUploadAtIndex,
    cancelAllUploads,
    handleUploadModalClose,
    handleFileUpload,
    handleRetryItem,
    assignDocumentId,
    setAssignDocumentId,
    assignDocumentName,
    setAssignDocumentName,
    assignSaveError,
    setAssignSaveError,
    uploadCollections,
    assignCollections,
    docCollectionsQuery,
    assignCollectionsMutation,
    capabilities,
    selectedIds,
    deleteModalState,
    setDeleteModalState,
    deleteMutation,
    bulkDeleteMutation,
  } = ctl;

  return (
    <div
      className="relative min-h-full"
      onDragOver={ctl.handlePageUploadDragOver}
      onDragLeave={ctl.handlePageUploadDragLeave}
      onDrop={(event) => void ctl.handlePageUploadDrop(event)}
    >
      <ListTemplate
        title={t("label")}
        description={t("description")}
        actions={<DocumentsPageActions ctl={ctl} />}
        summary={
          ctl.documentsQuery.isSuccess && !ctl.isLibraryEmpty ? (
            <DocumentsSummary ctl={ctl} />
          ) : null
        }
        overlay={<SelectedDocumentPanel ctl={ctl} />}
      >
        <DocumentsListSection ctl={ctl} />
      </ListTemplate>

      {ctl.isPageDropActive ? (
        <div className="border-app-accent bg-app-surface/90 pointer-events-none absolute inset-2 z-20 flex items-start justify-center rounded-xl border-2 border-dashed pt-40">
          <p className="text-app-ink text-lg font-semibold">
            {ctl.tp("dropToUpload")}
          </p>
        </div>
      ) : null}

      <DocumentsUploadModal
        isOpen={isUploadModalOpen}
        canUpload={capabilities.canUpload}
        isUploading={isUploading}
        acceptedTypesLabel={ACCEPTED_UPLOAD_TYPES_LABEL}
        collections={uploadCollections.items}
        collectionSearch={uploadCollections}
        onRequestClose={handleUploadModalClose}
        onCancelAll={cancelAllUploads}
        onCancelItem={cancelUploadAtIndex}
        onRetryItem={handleRetryItem}
        onFilesSelected={handleFileUpload}
        feedback={uploadFeedback}
        progress={uploadProgress}
        uploadHistory={uploadHistory}
      />

      {assignDocumentId ? (
        <AssignCollectionsDialog
          documentName={assignDocumentName}
          collectionList={assignCollections.items}
          collectionSearch={assignCollections}
          loadingCollections={
            assignCollections.query.isLoading || docCollectionsQuery.isLoading
          }
          currentCollectionIds={(docCollectionsQuery.data?.items ?? []).map(
            (c) => c.collection_id,
          )}
          saving={assignCollectionsMutation.isPending}
          saveError={assignSaveError}
          onSave={(collectionIds) =>
            assignCollectionsMutation.mutate(collectionIds)
          }
          onClose={() => {
            setAssignDocumentId(null);
            setAssignDocumentName("");
            setAssignSaveError(null);
          }}
        />
      ) : null}

      <DeleteConfirmModal
        open={deleteModalState.open}
        filenames={deleteModalState.filenames}
        onCancel={() =>
          setDeleteModalState({ open: false, documentId: null, filenames: [] })
        }
        onConfirm={() => {
          if (deleteModalState.documentId) {
            deleteMutation.mutate(deleteModalState.documentId);
          } else {
            bulkDeleteMutation.mutate(Array.from(selectedIds));
          }
          setDeleteModalState({ open: false, documentId: null, filenames: [] });
        }}
      />
    </div>
  );
}
