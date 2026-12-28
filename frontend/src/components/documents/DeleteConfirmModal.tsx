"use client";

import { useTranslations } from "next-intl";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";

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
  const count = filenames.length;
  return (
    <ConfirmDialog
      open={open}
      title={count > 1 ? t("titlePlural", { count }) : t("titleSingle")}
      description={
        <>
          <p>
            {count > 1
              ? t("bodyPlural", { count })
              : t("bodySingle", { filename: filenames[0] })}
          </p>
          <p className="text-app-danger mt-3 font-medium">{t("warning")}</p>
        </>
      }
      confirmLabel={t("confirm")}
      onConfirm={onConfirm}
      onClose={onCancel}
    />
  );
}
