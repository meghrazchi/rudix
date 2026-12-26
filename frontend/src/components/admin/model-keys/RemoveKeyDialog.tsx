"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { modelKeyErrorKey } from "@/components/admin/model-keys/errors";
import { isReauthCancelledError } from "@/components/admin/model-keys/useReauth";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import type { ModelCredentialProvider } from "@/lib/schemas/model-credentials";

export function RemoveKeyDialog({
  provider,
  onConfirm,
  onClose,
}: {
  provider: ModelCredentialProvider;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}) {
  const t = useTranslations("adminModelKeys");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function confirm(): Promise<void> {
    setPending(true);
    setFailure(null);
    try {
      await onConfirm();
    } catch (caught) {
      setPending(false);
      if (isReauthCancelledError(caught) || isStepUpCancelledError(caught)) {
        return;
      }
      setFailure(t(`errors.${modelKeyErrorKey(caught)}`));
    }
  }

  return (
    <ConfirmDialog
      open
      title={t("remove.title", { provider: t(`providers.${provider}`) })}
      description={t("remove.description")}
      confirmLabel={t("remove.confirm")}
      pending={pending}
      error={failure}
      onConfirm={() => void confirm()}
      onClose={onClose}
    />
  );
}
