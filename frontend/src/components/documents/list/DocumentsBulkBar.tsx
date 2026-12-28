"use client";

import { Trash2 } from "lucide-react";

import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { Button } from "@/components/ui/Button";

/** Actions for the selected documents, above the table. */
export function DocumentsBulkBar({ ctl }: { ctl: DocumentsPageController }) {
  const { tp, selectedIds } = ctl;
  if (!ctl.someSelected || !ctl.capabilities.canDelete) return null;
  return (
    <div className="border-app-border flex flex-wrap items-center gap-3 border-b px-4 py-2 text-sm">
      <p className="text-app-ink me-auto font-medium">
        {selectedIds.size === 1
          ? tp("bulkSelectedSingle", { count: selectedIds.size })
          : tp("bulkSelectedPlural", { count: selectedIds.size })}
      </p>
      <Button
        variant="danger"
        size="sm"
        disabled={ctl.isBulkDeleting}
        icon={<Trash2 aria-hidden="true" className="h-4 w-4" />}
        onClick={() =>
          ctl.setDeleteModalState({
            open: true,
            documentId: null,
            filenames: ctl.documents
              .filter((document) => selectedIds.has(document.document_id))
              .map((document) => document.filename),
          })
        }
      >
        {tp("deleteSelected", { count: selectedIds.size })}
      </Button>
    </div>
  );
}
