"use client";

import { useState } from "react";
import { MoreHorizontal, RefreshCw, Upload } from "lucide-react";

import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { MenuItem } from "@/components/documents/MenuItem";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Popover } from "@/components/ui/Popover";

/** Upload as the one primary button; re-indexing everything sits in a menu. */
export function DocumentsPageActions({
  ctl,
}: {
  ctl: DocumentsPageController;
}) {
  const { tp, capabilities } = ctl;
  const [isConfirmOpen, setIsConfirmOpen] = useState(false);
  return (
    <>
      {capabilities.canReindex ? (
        <Popover
          label={tp("moreActions")}
          icon={<MoreHorizontal aria-hidden="true" className="h-5 w-5" />}
        >
          {(close) => (
            <div className="p-1">
              <MenuItem
                icon={<RefreshCw aria-hidden="true" />}
                label={
                  ctl.isReindexAllPending
                    ? tp("reindexAllQueuing")
                    : tp("reindexAll")
                }
                disabled={
                  ctl.reindexMutation.isPending ||
                  ctl.isReindexAllPending ||
                  ctl.reindexAllEligibleCount <= 0
                }
                onClick={() => {
                  close();
                  setIsConfirmOpen(true);
                }}
              />
            </div>
          )}
        </Popover>
      ) : null}
      {capabilities.canUpload && !ctl.isLibraryEmpty ? (
        <Button
          variant="primary"
          icon={<Upload aria-hidden="true" className="h-4 w-4" />}
          onClick={() => ctl.setIsUploadModalOpen(true)}
        >
          {tp("uploadDocument")}
        </Button>
      ) : null}
      <ConfirmDialog
        open={isConfirmOpen}
        destructive={false}
        title={tp("reindexAllConfirmTitle")}
        description={tp("reindexAllConfirmBody", {
          count: ctl.reindexAllEligibleCount,
        })}
        confirmLabel={tp("reindexAll")}
        onClose={() => setIsConfirmOpen(false)}
        onConfirm={() => {
          setIsConfirmOpen(false);
          void ctl.handleReindexAllNonIndexedDocuments();
        }}
      />
    </>
  );
}

/** Indexing state of the whole library in one line. */
export function DocumentsSummary({ ctl }: { ctl: DocumentsPageController }) {
  const { tp } = ctl;
  const parts = [
    tp("fileCount", { count: ctl.allDocumentsStatusCount }),
    tp("indexedCount", { count: ctl.indexedStatusCount }),
    ctl.processingStatusCount > 0
      ? tp("processingCount", { count: ctl.processingStatusCount })
      : null,
    ctl.failedStatusCount > 0
      ? tp("failedCount", { count: ctl.failedStatusCount })
      : null,
    ctl.capabilities.canUpload ? null : tp("readOnlyRole"),
  ].filter((part): part is string => part !== null);
  const feedback = ctl.uploadFeedback;
  return (
    <div className="space-y-2 text-sm">
      <p className="text-app-ink-muted flex flex-wrap gap-x-4 gap-y-1">
        {parts.map((part) => (
          <span key={part}>{part}</span>
        ))}
      </p>
      {feedback ? (
        <p role="status" className="text-app-ink">
          {tp("lastUploadState")}{" "}
          <span className="font-medium">{feedback.state}</span>.{" "}
          {feedback.message}
          {feedback.requestId ? ` (Trace ID: ${feedback.requestId})` : ""}
        </p>
      ) : null}
    </div>
  );
}
