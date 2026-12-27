"use client";

import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import clsx from "clsx";
import { CloudUpload } from "lucide-react";
import { useTranslations } from "next-intl";

import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import {
  NO_DETAILS,
  toMetadata,
  UploadDetails,
} from "@/components/documents/upload/UploadDetails";
import { UploadHistory } from "@/components/documents/upload/UploadHistory";
import { UploadQueue } from "@/components/documents/upload/UploadQueue";
import type {
  UploadBatchRecord,
  UploadFeedbackState,
  UploadProgressState,
} from "@/components/documents/upload/types";
import { Dialog } from "@/components/ui/Overlay";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import type { UploadDocumentMetadata } from "@/lib/api/documents";

export type {
  UploadBatchRecord,
  UploadFeedbackState,
  UploadProgressItem,
  UploadProgressItemState,
  UploadProgressState,
} from "@/components/documents/upload/types";

type DocumentsUploadModalProps = {
  isOpen: boolean;
  canUpload: boolean;
  isUploading: boolean;
  acceptedTypesLabel: string;
  collections: CollectionListItemResponse[];
  /** Server-side collection search and load more for the collection select. */
  collectionSearch?: CollectionSearchList;
  onRequestClose: () => void;
  onCancelAll: () => void;
  onCancelItem: (index: number) => void;
  onRetryItem: (index: number) => void;
  onFilesSelected: (
    files: File[],
    metadata: UploadDocumentMetadata,
  ) => Promise<void>;
  feedback: UploadFeedbackState | null;
  progress: UploadProgressState | null;
  uploadHistory: UploadBatchRecord[];
};

const FEEDBACK_CLASS: Record<UploadFeedbackState["state"], string> = {
  idle: "bg-app-subtle",
  uploading: "bg-app-subtle",
  queued: "bg-app-warning-soft",
  success: "bg-app-success-soft",
  failed: "bg-app-danger-soft",
  canceled: "bg-app-subtle",
};

function DropZone({
  enabled,
  hint,
  onFiles,
}: {
  enabled: boolean;
  hint: string;
  onFiles: (files: File[]) => Promise<void>;
}) {
  const t = useTranslations("documents.uploadModal");
  const inputRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  async function take(list: FileList | null) {
    const files = Array.from(list ?? []);
    if (enabled && files.length > 0) await onFiles(files);
  }
  function onDrag(event: DragEvent, isOver: boolean) {
    event.preventDefault();
    event.stopPropagation();
    setOver(isOver && enabled);
  }
  async function onChange(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    await take(input.files);
    // The same file can be picked again after a failure.
    input.value = "";
  }

  return (
    <div>
      <button
        type="button"
        data-overlay-autofocus="true"
        disabled={!enabled}
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => onDrag(event, true)}
        onDragLeave={(event) => onDrag(event, false)}
        onDrop={(event) => {
          onDrag(event, false);
          void take(event.dataTransfer.files);
        }}
        className={clsx(
          "app-focus flex w-full flex-col items-center rounded-lg border-2 border-dashed p-8 text-center disabled:cursor-not-allowed disabled:opacity-60",
          over
            ? "border-app-accent bg-app-accent-soft"
            : "border-app-border hover:bg-app-subtle",
        )}
      >
        <CloudUpload aria-hidden="true" className="text-app-accent h-8 w-8" />
        <span className="mt-3 text-base font-medium">
          {over ? t("dropzoneRelease") : t("dropzoneBrowse")}
        </span>
        <span className="text-app-ink-muted mt-1">{hint}</span>
      </button>
      <input
        ref={inputRef}
        type="file"
        className="hidden"
        accept=".pdf,.txt,.docx"
        multiple
        onChange={(event) => void onChange(event)}
        disabled={!enabled}
      />
    </div>
  );
}

export function DocumentsUploadModal({
  isOpen,
  canUpload,
  isUploading,
  acceptedTypesLabel,
  collections,
  collectionSearch,
  onRequestClose,
  onCancelAll,
  onCancelItem,
  onRetryItem,
  onFilesSelected,
  feedback,
  progress,
  uploadHistory,
}: DocumentsUploadModalProps) {
  const t = useTranslations("documents.uploadModal");
  const tStates = useTranslations("states");
  const [details, setDetails] = useState(NO_DETAILS);

  return (
    <Dialog
      open={isOpen}
      onClose={onRequestClose}
      title={t("title")}
      description={t("subtitle", { types: acceptedTypesLabel })}
    >
      <div className="space-y-5">
        <DropZone
          enabled={canUpload && !isUploading}
          hint={
            !canUpload
              ? t("readOnly")
              : isUploading
                ? t("uploadsRunning")
                : t("supportedTypes")
          }
          onFiles={(files) => onFilesSelected(files, toMetadata(details))}
        />
        <UploadDetails
          values={details}
          onChange={(changed) =>
            setDetails((before) => ({ ...before, ...changed }))
          }
          collections={collections}
          collectionSearch={collectionSearch}
          disabled={isUploading}
        />
        {progress && progress.total > 0 ? (
          <UploadQueue
            progress={progress}
            canUpload={canUpload}
            onCancelAll={onCancelAll}
            onCancelItem={onCancelItem}
            onRetryItem={onRetryItem}
          />
        ) : null}
        {feedback ? (
          <p
            role="status"
            className={clsx(
              "rounded-lg px-3 py-2",
              FEEDBACK_CLASS[feedback.state],
            )}
          >
            {feedback.message}
            {feedback.requestId
              ? ` (${tStates("traceId")} ${feedback.requestId})`
              : null}
          </p>
        ) : null}
        {uploadHistory.length > 0 ? (
          <UploadHistory batches={uploadHistory} />
        ) : null}
      </div>
    </Dialog>
  );
}
