"use client";

import { Button } from "@/components/ui/Button";
import { useCallback, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { modelKeyErrorKey } from "@/components/admin/model-keys/errors";
import { isReauthCancelledError } from "@/components/admin/model-keys/useReauth";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import type { ModelCredentialProvider } from "@/lib/schemas/model-credentials";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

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
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const close = useCallback(() => onClose(), [onClose]);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });
  const providerName = t(`providers.${provider}`);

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
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-key-remove-title"
        className="border-app-border bg-app-surface text-app-ink w-full max-w-md rounded-lg border p-6"
      >
        <h2 id="model-key-remove-title" className="text-lg font-semibold">
          {t("remove.title", { provider: providerName })}
        </h2>
        <p className="text-app-ink mt-1 mb-4 text-sm">
          {t("remove.description")}
        </p>
        {failure ? (
          <p role="alert" className="text-app-danger mb-3 text-sm">
            {failure}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button onClick={close}>{t("remove.cancel")}</Button>
          <Button
            disabled={pending}
            onClick={() => void confirm()}
            variant="danger"
          >
            {pending ? t("remove.removing") : t("remove.confirm")}
          </Button>
        </div>
      </div>
    </div>
  );
}
