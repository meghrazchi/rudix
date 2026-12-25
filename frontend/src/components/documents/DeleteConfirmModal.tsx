"use client";

import { useEffect, useRef } from "react";

import { useTranslations } from "next-intl";

export type DeleteConfirmModalProps = {
  open: boolean;
  filenames: string[];
  onConfirm: () => void;
  onCancel: () => void;
};

export function DeleteConfirmModal({
  open,
  filenames,
  onConfirm,
  onCancel,
}: DeleteConfirmModalProps) {
  const t = useTranslations("documents.deleteModal");
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) {
      cancelRef.current?.focus();
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        onCancel();
      }
    }
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [open, onCancel]);

  if (!open) return null;

  const isBulk = filenames.length > 1;
  const title = isBulk
    ? t("titlePlural", { count: filenames.length })
    : t("titleSingle");

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="delete-modal-title"
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
    >
      <div className="bg-app-surface ring-app-border w-full max-w-md rounded-lg ring-1">
        <div className="border-app-border flex items-start gap-3 border-b px-6 py-4">
          <span className="material-symbols-outlined text-app-danger mt-0.5">
            warning
          </span>
          <h2
            id="delete-modal-title"
            className="text-app-ink text-base font-semibold"
          >
            {title}
          </h2>
        </div>

        <div className="px-6 py-4">
          {isBulk ? (
            <p className="text-app-ink-muted text-sm">
              {t("bodyPlural", { count: filenames.length })}
            </p>
          ) : (
            <p className="text-app-ink-muted text-sm">
              {t("bodySingle", { filename: filenames[0] })}
            </p>
          )}
          <p className="text-app-danger mt-3 text-sm font-semibold">
            {t("warning")}
          </p>
        </div>

        <div className="border-app-border flex justify-end gap-3 border-t px-6 py-4">
          <button
            ref={cancelRef}
            type="button"
            onClick={onCancel}
            className="border-app-border text-app-ink hover:bg-app-subtle rounded-lg border px-4 py-2 text-sm font-semibold"
          >
            {t("cancel")}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className="bg-app-danger text-app-on-accent hover:bg-app-danger-hover rounded-lg px-4 py-2 text-sm font-semibold"
          >
            {t("confirm")}
          </button>
        </div>
      </div>
    </div>
  );
}
