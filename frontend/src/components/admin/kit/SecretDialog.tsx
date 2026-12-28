"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/admin/kit/CopyField";
import { Notice } from "@/components/admin/kit/Notice";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Overlay";

/**
 * Shows a new secret once. The parent holds the value only while this dialog
 * is open and must drop it in `onDone`; nothing here stores or logs it.
 */
export function SecretDialog({
  title,
  label,
  secret,
  onDone,
  children,
}: {
  title: string;
  label: string;
  /** Null closes the dialog. */
  secret: string | null;
  onDone: () => void;
  /** What to do with it, in a line or two. */
  children?: ReactNode;
}) {
  const t = useTranslations("adminKit");
  return (
    <Dialog
      open={secret !== null}
      onClose={onDone}
      title={title}
      footer={
        <Button variant="primary" onClick={onDone}>
          {t("secretSaved")}
        </Button>
      }
    >
      <div className="space-y-4">
        <Notice tone="warning">{t("secretOnce")}</Notice>
        <CopyField label={label} value={secret ?? ""} />
        {children}
      </div>
    </Dialog>
  );
}
