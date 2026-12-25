"use client";

import {
  useCallback,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";

import { useLocale, useTranslations } from "next-intl";

import { useOverlayFocus } from "@/lib/use-overlay-focus";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { UploadCollectionSelect } from "@/components/documents/list/UploadCollectionSelect";
import type { UploadDocumentMetadata } from "@/lib/api/documents";
import {
  UPLOAD_LANGUAGES,
  UPLOAD_RETENTION_CLASSES,
} from "@/lib/api/documents";

type UploadState =
  | "idle"
  | "uploading"
  | "queued"
  | "success"
  | "failed"
  | "canceled";

export type UploadFeedbackState = {
  state: UploadState;
  message: string;
  requestId?: string | null;
};

export type UploadProgressItemState =
  | "pending"
  | "uploading"
  | "queued"
  | "queued_duplicate"
  | "success"
  | "failed"
  | "canceled";

export type UploadProgressItem = {
  fileName: string;
  state: UploadProgressItemState;
  message?: string | null;
  requestId?: string | null;
  canRetry?: boolean;
};

export type UploadProgressState = {
  total: number;
  completed: number;
  currentFileName: string | null;
  items: UploadProgressItem[];
};

export type UploadBatchRecord = {
  id: string;
  startedAt: string;
  total: number;
  succeeded: number;
  failed: number;
  canceled: number;
  files: string[];
};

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

function feedbackClasses(state: UploadState): string {
  if (state === "failed") {
    return "mt-3 rounded-lg border border-app-danger/25 bg-app-danger-soft px-3 py-2 text-sm text-app-danger";
  }
  if (state === "queued") {
    return "mt-3 rounded-lg border border-app-warning/25 bg-app-warning-soft px-3 py-2 text-sm text-app-warning";
  }
  if (state === "success") {
    return "mt-3 rounded-lg border border-app-success/25 bg-app-success-soft px-3 py-2 text-sm text-app-success";
  }
  if (state === "canceled") {
    return "mt-3 rounded-lg border border-app-border bg-app-subtle px-3 py-2 text-sm text-app-ink-muted";
  }
  return "mt-3 rounded-lg border border-app-border bg-app-surface px-3 py-2 text-sm text-app-ink";
}

function progressStateClass(state: UploadProgressItemState): string {
  if (state === "failed") {
    return "bg-app-danger-soft text-app-danger";
  }
  if (state === "queued" || state === "success") {
    return "bg-app-success-soft text-app-success";
  }
  if (state === "queued_duplicate") {
    return "bg-app-warning-soft text-app-warning";
  }
  if (state === "uploading") {
    return "bg-app-warning-soft text-app-warning";
  }
  if (state === "canceled") {
    return "bg-app-muted text-app-ink-muted";
  }
  return "bg-app-subtle text-app-ink-muted";
}

function fileIconName(fileName: string): "picture_as_pdf" | "description" {
  if (fileName.toLowerCase().endsWith(".pdf")) {
    return "picture_as_pdf";
  }
  return "description";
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
  const locale = useLocale();
  const langDisplayNames = useMemo(
    () => new Intl.DisplayNames([locale], { type: "language" }),
    [locale],
  );
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [metaOpen, setMetaOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [collectionId, setCollectionId] = useState("");
  const [source, setSource] = useState("");
  const [language, setLanguage] = useState("");
  const [retentionClass, setRetentionClass] = useState("");
  const [notes, setNotes] = useState("");
  const [tagsInput, setTagsInput] = useState("");

  const handleClose = useCallback(() => {
    onRequestClose();
  }, [onRequestClose]);

  useOverlayFocus({
    isOpen,
    containerRef: dialogRef,
    onClose: handleClose,
  });

  if (!isOpen) {
    return null;
  }

  function buildMetadata(): UploadDocumentMetadata {
    const tags = tagsInput
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    return {
      collection_id: collectionId || null,
      source: source.trim() || null,
      language: language || null,
      retention_class: retentionClass || null,
      notes: notes.trim() || null,
      tags,
    };
  }

  async function handleFileUpload(files: File[]) {
    await onFilesSelected(files, buildMetadata());
  }

  async function onFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const files = Array.from(event.currentTarget.files ?? []);
    if (files.length === 0) {
      return;
    }
    await handleFileUpload(files);
    input.value = "";
  }

  async function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setDragActive(false);

    if (!canUpload || isUploading) {
      return;
    }

    const files = Array.from(event.dataTransfer.files ?? []);
    if (files.length === 0) {
      return;
    }
    await handleFileUpload(files);
  }

  function onDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (canUpload && !isUploading) {
      setDragActive(true);
    }
  }

  function onDragLeave(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setDragActive(false);
  }

  const hasHistory = uploadHistory.length > 0;
  const activeUploads =
    progress?.items.filter(
      (i) => i.state === "pending" || i.state === "uploading",
    ).length ?? 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center px-4">
      <div
        className="bg-app-overlay absolute inset-0 backdrop-blur-sm"
        onClick={handleClose}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="documents-upload-modal-title"
        aria-describedby="documents-upload-modal-description"
        className="border-app-border bg-app-surface relative flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border shadow-lg"
        onClick={(event) => event.stopPropagation()}
      >
        {/* Header */}
        <div className="border-app-border flex shrink-0 items-center justify-between border-b px-6 py-4">
          <div>
            <h3
              id="documents-upload-modal-title"
              className="text-app-ink text-xl font-semibold"
            >
              {t("title")}
            </h3>
            <p
              id="documents-upload-modal-description"
              className="text-app-ink-muted text-sm"
            >
              {t("subtitle", { types: acceptedTypesLabel })}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {hasHistory && (
              <button
                type="button"
                onClick={() => setHistoryOpen((v) => !v)}
                aria-label={t("historyAriaLabel")}
                title={t("historyAriaLabel")}
                className={`text-app-ink-muted hover:bg-app-subtle hover:text-app-ink rounded-full p-1.5 transition-colors ${historyOpen ? "bg-app-surface text-app-ink" : ""}`}
              >
                <span
                  className="material-symbols-outlined text-[20px]"
                  aria-hidden="true"
                >
                  history
                </span>
              </button>
            )}
            <button
              type="button"
              data-overlay-autofocus="true"
              onClick={handleClose}
              aria-label={t("closeAriaLabel")}
              className="text-app-ink-muted hover:bg-app-subtle hover:text-app-ink cursor-pointer rounded-full p-1 transition-colors"
            >
              <span className="material-symbols-outlined">close</span>
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto">
          {/* Upload history panel */}
          {historyOpen && hasHistory && (
            <div className="border-app-border bg-app-surface border-b px-6 py-4">
              <h4 className="text-app-ink-muted mb-3 text-xs font-semibold">
                {t("historyTitle")}
              </h4>
              <ul className="space-y-2">
                {uploadHistory.map((batch) => (
                  <li
                    key={batch.id}
                    className="border-app-border bg-app-surface rounded-lg border px-3 py-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-app-ink-muted">
                        {new Date(batch.startedAt).toLocaleTimeString()} —{" "}
                        {batch.total} file{batch.total !== 1 ? "s" : ""}
                      </span>
                      <div className="flex gap-2">
                        {batch.succeeded > 0 && (
                          <span className="bg-app-success-soft text-app-success rounded-md px-2 py-0.5 font-semibold">
                            {batch.succeeded} {t("historyOk")}
                          </span>
                        )}
                        {batch.failed > 0 && (
                          <span className="bg-app-danger-soft text-app-danger rounded-md px-2 py-0.5 font-semibold">
                            {batch.failed} {t("historyFailed")}
                          </span>
                        )}
                        {batch.canceled > 0 && (
                          <span className="bg-app-muted text-app-ink-muted rounded-md px-2 py-0.5 font-semibold">
                            {batch.canceled} {t("historyCanceled")}
                          </span>
                        )}
                      </div>
                    </div>
                    <p className="text-app-ink-subtle mt-0.5 truncate">
                      {batch.files.join(", ")}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="space-y-5 p-6">
            {/* Drop zone */}
            <div
              onDrop={(event) => {
                void onDrop(event);
              }}
              onDragOver={onDragOver}
              onDragLeave={onDragLeave}
              className={`rounded-lg border-2 border-dashed p-8 text-center transition ${
                dragActive
                  ? "border-app-accent bg-app-surface"
                  : "border-app-border bg-app-surface"
              } ${canUpload && !isUploading ? "cursor-pointer" : "opacity-75"}`}
              role="button"
              tabIndex={canUpload && !isUploading ? 0 : -1}
              aria-label={t("dropzoneBrowse")}
              onClick={() => {
                if (!canUpload || isUploading) {
                  return;
                }
                fileInputRef.current?.click();
              }}
              onKeyDown={(event) => {
                if (!canUpload || isUploading) {
                  return;
                }
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept=".pdf,.txt,.docx"
                multiple
                onChange={(event) => {
                  void onFileInputChange(event);
                }}
                disabled={!canUpload || isUploading}
              />
              <div className="bg-app-accent-soft mx-auto mb-3 flex h-16 w-16 items-center justify-center rounded-full">
                <span className="material-symbols-outlined text-app-accent text-3xl">
                  {dragActive ? "upload_file" : "cloud_upload"}
                </span>
              </div>
              <p className="text-app-ink text-base font-semibold">
                {dragActive ? t("dropzoneRelease") : t("dropzoneBrowse")}
              </p>
              <p className="text-app-ink-muted mt-1 text-sm">
                {isUploading ? t("uploadsRunning") : t("supportedTypes")}
              </p>
              {!canUpload ? (
                <p className="text-app-ink-muted mt-2 text-xs">
                  {t("readOnly")}
                </p>
              ) : null}
            </div>

            {/* Metadata fields */}
            <div className="border-app-border rounded-lg border">
              <button
                type="button"
                onClick={() => setMetaOpen((v) => !v)}
                aria-expanded={metaOpen}
                aria-label={t("detailsToggle")}
                className="text-app-accent hover:bg-app-subtle flex w-full items-center justify-between px-4 py-3 text-start text-sm font-semibold"
              >
                <span className="flex items-center gap-1.5">
                  <span
                    className="material-symbols-outlined text-[18px]"
                    aria-hidden="true"
                  >
                    tune
                  </span>
                  {t("detailsToggle")}
                </span>
                <span
                  className="material-symbols-outlined text-app-ink-subtle text-[18px]"
                  aria-hidden="true"
                >
                  {metaOpen ? "expand_less" : "expand_more"}
                </span>
              </button>

              {metaOpen && (
                <div className="border-app-border grid grid-cols-1 gap-3 border-t p-4 sm:grid-cols-2">
                  {/* Collection */}
                  <UploadCollectionSelect
                    collections={collections}
                    collectionSearch={collectionSearch}
                    value={collectionId}
                    onChange={setCollectionId}
                    disabled={isUploading}
                  />

                  {/* Tags */}
                  <div className="sm:col-span-2">
                    <label
                      htmlFor="upload-tags"
                      className="text-app-ink-muted mb-1 block text-xs font-semibold"
                    >
                      {t("tagsLabel")}
                      <span className="text-app-ink-subtle ms-1 font-normal normal-case">
                        {t("tagsHint")}
                      </span>
                    </label>
                    <input
                      id="upload-tags"
                      type="text"
                      value={tagsInput}
                      onChange={(e) => setTagsInput(e.target.value)}
                      placeholder="compliance, legal, 2026"
                      className="border-app-border-control bg-app-surface text-app-ink placeholder:text-app-ink-subtle focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
                      disabled={isUploading}
                    />
                  </div>

                  {/* Source */}
                  <div>
                    <label className="text-app-ink-muted mb-1 block text-xs font-semibold">
                      {t("sourceLabel")}
                    </label>
                    <input
                      type="text"
                      value={source}
                      onChange={(e) => setSource(e.target.value)}
                      placeholder="https://example.com/doc"
                      maxLength={512}
                      className="border-app-border-control bg-app-surface text-app-ink placeholder:text-app-ink-subtle focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
                      disabled={isUploading}
                    />
                  </div>

                  {/* Language */}
                  <div>
                    <label className="text-app-ink-muted mb-1 block text-xs font-semibold">
                      {t("languageLabel")}
                    </label>
                    <select
                      value={language}
                      onChange={(e) => setLanguage(e.target.value)}
                      className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
                      disabled={isUploading}
                    >
                      <option value="">{t("languageAuto")}</option>
                      {UPLOAD_LANGUAGES.map((l) => (
                        <option key={l.code} value={l.code}>
                          {langDisplayNames.of(l.code) ?? l.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  {/* Retention class */}
                  <div>
                    <label className="text-app-ink-muted mb-1 block text-xs font-semibold">
                      {t("retentionLabel")}
                    </label>
                    <select
                      value={retentionClass}
                      onChange={(e) => setRetentionClass(e.target.value)}
                      className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
                      disabled={isUploading}
                    >
                      <option value="">{t("retentionDefault")}</option>
                      {UPLOAD_RETENTION_CLASSES.map((r) => (
                        <option key={r.value} value={r.value}>
                          {t(`retentionClass.${r.value}`)}
                        </option>
                      ))}
                    </select>
                  </div>

                  {/* Notes */}
                  <div className="sm:col-span-2">
                    <label className="text-app-ink-muted mb-1 block text-xs font-semibold">
                      {t("notesLabel")}
                    </label>
                    <textarea
                      value={notes}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Internal notes about this upload batch…"
                      maxLength={4096}
                      rows={2}
                      className="border-app-border-control bg-app-surface text-app-ink placeholder:text-app-ink-subtle focus:ring-app-accent/20 w-full resize-none rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
                      disabled={isUploading}
                    />
                  </div>
                </div>
              )}
            </div>

            {/* File type badges when idle */}
            {(!progress || progress.total === 0) && (
              <div className="flex flex-wrap gap-2">
                <span className="border-app-border bg-app-surface text-app-ink-muted rounded-md border px-3 py-1 text-xs font-semibold">
                  PDF
                </span>
                <span className="border-app-border bg-app-surface text-app-ink-muted rounded-md border px-3 py-1 text-xs font-semibold">
                  DOCX
                </span>
                <span className="border-app-border bg-app-surface text-app-ink-muted rounded-md border px-3 py-1 text-xs font-semibold">
                  TXT
                </span>
              </div>
            )}
          </div>

          {/* Upload queue */}
          {progress && progress.total > 0 && (
            <div className="border-app-border space-y-3 border-t px-6 py-5">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-app-ink-muted text-xs font-semibold">
                  {t("queueTitle", { active: activeUploads })}
                </h4>
                <div className="flex items-center gap-3">
                  <span className="text-app-ink-muted text-xs font-semibold">
                    {t("queueProgress", {
                      done: progress.completed,
                      total: progress.total,
                    })}
                  </span>
                  {activeUploads > 0 && canUpload && (
                    <button
                      type="button"
                      onClick={onCancelAll}
                      className="text-app-danger hover:text-app-danger text-xs font-semibold"
                    >
                      {t("cancelAll")}
                    </button>
                  )}
                </div>
              </div>
              <div className="bg-app-subtle h-1.5 overflow-hidden rounded-full">
                <div
                  className="bg-app-accent h-full transition-all"
                  style={{
                    width: `${Math.min(
                      100,
                      Math.round((progress.completed / progress.total) * 100),
                    )}%`,
                  }}
                />
              </div>
              <ul className="max-h-56 space-y-2 overflow-y-auto">
                {progress.items.map((item, index) => (
                  <li
                    key={`${item.fileName}-${index}`}
                    className="border-app-border bg-app-surface rounded-lg border p-3"
                  >
                    <div className="flex items-center gap-3">
                      <div className="bg-app-accent-soft flex h-10 w-10 shrink-0 items-center justify-center rounded-lg">
                        <span className="material-symbols-outlined text-app-accent">
                          {fileIconName(item.fileName)}
                        </span>
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="mb-1 flex items-center justify-between gap-2">
                          <span className="text-app-ink truncate text-sm font-semibold">
                            {item.fileName}
                          </span>
                          <span
                            className={`shrink-0 rounded-md px-2 py-0.5 text-xs font-semibold ${progressStateClass(item.state)}`}
                          >
                            {item.state === "queued"
                              ? t("queuedForIndexing")
                              : item.state === "queued_duplicate"
                                ? t("duplicateQueued")
                                : item.state}
                          </span>
                        </div>
                        {item.state === "uploading" ? (
                          <p className="text-app-accent text-xs">
                            {t("uploading")}
                          </p>
                        ) : null}
                        {item.message ? (
                          <p className="text-app-ink-muted mt-0.5 text-xs break-words">
                            {item.message}
                            {item.requestId
                              ? ` (Trace ID: ${item.requestId})`
                              : ""}
                          </p>
                        ) : null}
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        {item.state === "failed" &&
                          item.canRetry &&
                          canUpload && (
                            <button
                              type="button"
                              onClick={() => onRetryItem(index)}
                              aria-label={`Retry upload for ${item.fileName}`}
                              title="Retry upload"
                              className="text-app-accent hover:bg-app-accent-soft rounded p-1 transition-colors"
                            >
                              <span className="material-symbols-outlined text-[18px]">
                                refresh
                              </span>
                            </button>
                          )}
                        {(item.state === "pending" ||
                          item.state === "uploading") &&
                        canUpload ? (
                          <button
                            type="button"
                            onClick={() => onCancelItem(index)}
                            aria-label={`Cancel upload for ${item.fileName}`}
                            className="text-app-ink-muted hover:text-app-danger rounded p-1 transition-colors"
                          >
                            <span className="material-symbols-outlined text-[18px]">
                              cancel
                            </span>
                          </button>
                        ) : null}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {feedback ? (
            <p
              role="status"
              className={`${feedbackClasses(feedback.state)} mx-6 mb-5`}
            >
              {feedback.message}
              {feedback.requestId ? ` (Trace ID: ${feedback.requestId})` : ""}
            </p>
          ) : null}
        </div>
      </div>
    </div>
  );
}
