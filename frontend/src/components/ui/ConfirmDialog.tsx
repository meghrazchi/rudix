"use client";

import { useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";

export type ConfirmDialogProps = {
  open: boolean;
  title: string;
  /** What happens, and whether it can be undone. */
  description: ReactNode;
  confirmLabel: string;
  onConfirm: () => void;
  onClose: () => void;
  /** Red button for deletion and revocation. Default true. */
  destructive?: boolean;
  pending?: boolean;
  /** The person must type this text first (names of important things). */
  typeToConfirm?: string;
  /** Error of the last attempt, translated. */
  error?: string | null;
};

export function ConfirmDialog({ open, ...props }: ConfirmDialogProps) {
  // Mounted per opening, so the typed text never survives a close.
  return open ? <ConfirmDialogBody {...props} /> : null;
}

function ConfirmDialogBody({
  title,
  description,
  confirmLabel,
  onConfirm,
  onClose,
  destructive = true,
  pending = false,
  typeToConfirm,
  error,
}: Omit<ConfirmDialogProps, "open">) {
  const t = useTranslations("ui");
  const [typed, setTyped] = useState("");
  const blocked = Boolean(typeToConfirm) && typed.trim() !== typeToConfirm;
  return (
    <Dialog
      open
      onClose={onClose}
      title={title}
      description={description}
      footer={
        <>
          <Button
            data-overlay-autofocus={typeToConfirm ? undefined : "true"}
            onClick={onClose}
          >
            {t("cancel")}
          </Button>
          <Button
            variant={destructive ? "danger" : "primary"}
            onClick={onConfirm}
            loading={pending}
            disabled={blocked}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      {typeToConfirm || error ? (
        <div className="space-y-3">
          {typeToConfirm ? (
            <Field label={t("typeToConfirm", { text: typeToConfirm })}>
              <Input
                data-overlay-autofocus="true"
                value={typed}
                onChange={(event) => setTyped(event.target.value)}
                autoComplete="off"
              />
            </Field>
          ) : null}
          {error ? (
            <p role="alert" className="text-app-danger">
              {error}
            </p>
          ) : null}
        </div>
      ) : null}
    </Dialog>
  );
}
