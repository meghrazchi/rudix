"use client";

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-key-remove-title"
        className="w-full max-w-md rounded-2xl border border-[#c7c4d8] bg-white p-6 text-[#1b1b24] shadow-xl"
      >
        <h2 id="model-key-remove-title" className="text-lg font-semibold">
          {t("remove.title", { provider: providerName })}
        </h2>
        <p className="mt-1 mb-4 text-sm text-[#464555]">
          {t("remove.description")}
        </p>
        {failure ? (
          <p role="alert" className="mb-3 text-sm text-rose-700">
            {failure}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={close}
            className="rounded-xl border border-[#c7c4d8] px-4 py-2 text-sm font-semibold"
          >
            {t("remove.cancel")}
          </button>
          <button
            type="button"
            disabled={pending}
            onClick={() => void confirm()}
            className="rounded-xl bg-rose-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
          >
            {pending ? t("remove.removing") : t("remove.confirm")}
          </button>
        </div>
      </div>
    </div>
  );
}
