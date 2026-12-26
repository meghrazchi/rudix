"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import type { TeamMember } from "@/lib/api/team";

/** Owner-only confirmation with a reason (stored in the audit row). */
export function ResetMfaDialog({
  member,
  isPending,
  error,
  onConfirm,
  onCancel,
}: {
  member: TeamMember;
  isPending: boolean;
  error: string | null;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const t = useTranslations("authMfa.reset");
  const [reason, setReason] = useState("");
  return (
    <Dialog
      open
      onClose={onCancel}
      title={t("title")}
      description={t("description", { name: member.name || member.email })}
      footer={
        <>
          <Button onClick={onCancel}>{t("cancel")}</Button>
          <Button
            variant="danger"
            loading={isPending}
            disabled={reason.trim().length < 3}
            onClick={() => onConfirm(reason)}
          >
            {isPending ? t("resetting") : t("confirm")}
          </Button>
        </>
      }
    >
      <Field label={t("reasonLabel")} error={error}>
        <Input
          data-overlay-autofocus="true"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          maxLength={500}
        />
      </Field>
    </Dialog>
  );
}
