"use client";

import {
  Download,
  Eye,
  FileText,
  FolderPlus,
  MoreHorizontal,
  RefreshCw,
  Trash2,
} from "lucide-react";

import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { MenuItem } from "@/components/documents/MenuItem";
import { Popover } from "@/components/ui/Popover";
import type { DocumentListItemResponse } from "@/lib/api/documents";
import { canDeleteDocument, canReindexDocument } from "@/lib/documents-ui";

/** Address of a document's own page, with the way back to this list. */
export function documentHref(documentId: string, listHref: string): string {
  return `/documents/${encodeURIComponent(documentId)}?back=${encodeURIComponent(listHref)}`;
}

/** Every action of one document, in one menu. */
export function DocumentRowMenu({
  ctl,
  document,
}: {
  ctl: DocumentsPageController;
  document: DocumentListItemResponse;
}) {
  const { tp, capabilities } = ctl;
  const id = document.document_id;
  const isGone =
    document.status === "deleted" || document.status === "deleting";
  return (
    <Popover
      floating
      size="sm"
      label={tp("rowActions", { filename: document.filename })}
      icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
    >
      {(close) => {
        const run = (action: () => void) => () => {
          close();
          action();
        };
        return (
          <div className="w-56 p-1">
            <MenuItem
              icon={<Eye aria-hidden="true" />}
              label={tp("inspect")}
              onClick={run(() => ctl.inspectDocument(id))}
            />
            <MenuItem
              icon={<FileText aria-hidden="true" />}
              label={tp("viewDetail")}
              href={documentHref(id, ctl.currentListHref)}
            />
            <MenuItem
              icon={<Download aria-hidden="true" />}
              label={tp("download")}
              disabled={isGone || ctl.pendingDownloadDocumentId === id}
              onClick={run(() =>
                ctl.downloadMutation.mutate({
                  documentId: id,
                  filename: document.filename,
                }),
              )}
            />
            <MenuItem
              icon={<FolderPlus aria-hidden="true" />}
              label={tp("assignCollections")}
              onClick={run(() => {
                ctl.setAssignDocumentId(id);
                ctl.setAssignDocumentName(document.filename);
                ctl.setAssignSaveError(null);
              })}
            />
            <MenuItem
              icon={<RefreshCw aria-hidden="true" />}
              label={tp("reindex")}
              disabled={
                !capabilities.canReindex ||
                !canReindexDocument(document.status) ||
                ctl.pendingReindexDocumentId === id
              }
              onClick={run(() => ctl.reindexMutation.mutate(id))}
            />
            <MenuItem
              danger
              icon={<Trash2 aria-hidden="true" />}
              label={tp("delete")}
              disabled={
                !capabilities.canDelete ||
                !canDeleteDocument(document.status) ||
                ctl.pendingDeleteDocumentId === id
              }
              onClick={run(() =>
                ctl.setDeleteModalState({
                  open: true,
                  documentId: id,
                  filenames: [document.filename],
                }),
              )}
            />
          </div>
        );
      }}
    </Popover>
  );
}
