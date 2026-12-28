"use client";

import { useState } from "react";
import {
  Copy,
  Download,
  Hash,
  MessageSquare,
  MoreHorizontal,
  Network,
  RefreshCw,
  RotateCcw,
  Trash2,
  Workflow,
} from "lucide-react";

import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";
import { MenuItem } from "@/components/documents/MenuItem";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Popover } from "@/components/ui/Popover";
import { buildPipelineExplorerHref } from "@/lib/pipeline-links";

/** Ask as the primary action; everything else about the file in one menu. */
export function DocumentDetailActions({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const {
    documentId,
    td,
    capabilities,
    copyFeedback,
    copyMetadataValue,
    deleteMutation,
    reindexMutation,
    graphReindexMutation,
    downloadMutation,
  } = ctl;
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  return (
    <>
      {copyFeedback ? (
        <span role="status" className="text-app-ink-muted text-sm">
          {td("copied")}
        </span>
      ) : null}
      <Popover
        label={td("moreActions")}
        icon={<MoreHorizontal aria-hidden="true" className="h-5 w-5" />}
      >
        {(close) => {
          /** Closes the menu and drops the message of the last action. */
          const run = (action: () => void) => () => {
            close();
            ctl.setActionFeedback(null);
            ctl.setActionRequestId(null);
            action();
          };
          return (
            <div className="w-60 p-1">
              <MenuItem
                icon={<Workflow aria-hidden="true" />}
                label={td("viewPipeline")}
                href={buildPipelineExplorerHref({
                  runType: "document.process",
                  documentId,
                })}
              />
              <MenuItem
                icon={<Copy aria-hidden="true" />}
                label={td("copyDocumentId")}
                onClick={run(
                  () =>
                    void copyMetadataValue(detail.document_id, "document-id"),
                )}
              />
              <MenuItem
                icon={<Hash aria-hidden="true" />}
                label={td("copyChecksum")}
                disabled={!detail.checksum}
                onClick={run(
                  () => void copyMetadataValue(detail.checksum!, "checksum"),
                )}
              />
              {capabilities.canReindex ? (
                <>
                  <MenuItem
                    icon={<RefreshCw aria-hidden="true" />}
                    label={
                      reindexMutation.isPending
                        ? td("reindexQueueing")
                        : td("reindex")
                    }
                    disabled={!ctl.canReindex || reindexMutation.isPending}
                    onClick={run(() =>
                      reindexMutation.mutate({
                        label: td("reindexDefaultProfile"),
                      }),
                    )}
                  />
                  {ctl.canForceReindex ? (
                    <MenuItem
                      icon={<RotateCcw aria-hidden="true" />}
                      label={
                        reindexMutation.isPending
                          ? td("reindexQueueing")
                          : td("forceReindex")
                      }
                      disabled={reindexMutation.isPending}
                      onClick={run(() =>
                        reindexMutation.mutate({ force: true }),
                      )}
                    />
                  ) : null}
                  <MenuItem
                    icon={<Network aria-hidden="true" />}
                    label={
                      graphReindexMutation.isPending
                        ? td("reindexQueueing")
                        : td("graphReindex")
                    }
                    disabled={!ctl.canReindex || graphReindexMutation.isPending}
                    onClick={run(() => graphReindexMutation.mutate())}
                  />
                </>
              ) : null}
              {capabilities.canDelete ? (
                <MenuItem
                  danger
                  icon={<Trash2 aria-hidden="true" />}
                  label={
                    deleteMutation.isPending ? td("deleting") : td("delete")
                  }
                  disabled={!ctl.canDelete || deleteMutation.isPending}
                  onClick={run(() => setIsDeleteOpen(true))}
                />
              ) : null}
            </div>
          );
        }}
      </Popover>
      <Button
        icon={<Download aria-hidden="true" className="h-4 w-4" />}
        disabled={!ctl.canDownloadOriginal || downloadMutation.isPending}
        onClick={() => {
          ctl.setActionFeedback(null);
          ctl.setActionRequestId(null);
          downloadMutation.mutate();
        }}
      >
        {downloadMutation.isPending ? td("downloading") : td("download")}
      </Button>
      {ctl.canAskInChat ? (
        <Button
          variant="primary"
          icon={<MessageSquare aria-hidden="true" className="h-4 w-4" />}
          href={`/chat?document_id=${encodeURIComponent(documentId)}`}
        >
          {td("askInChat")}
        </Button>
      ) : null}
      <ConfirmDialog
        open={isDeleteOpen}
        title={td("delete")}
        description={td("deleteConfirm", { filename: detail.filename })}
        confirmLabel={td("delete")}
        onClose={() => setIsDeleteOpen(false)}
        onConfirm={() => {
          setIsDeleteOpen(false);
          deleteMutation.mutate();
        }}
      />
    </>
  );
}
