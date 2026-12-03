"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useCallback, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import {
  knownReason,
  modelKeyErrorKey,
} from "@/components/admin/model-keys/errors";
import { isReauthCancelledError } from "@/components/admin/model-keys/useReauth";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import {
  modelKeyFormSchema,
  type ModelCredentialProvider,
  type ModelKeyFormValues,
} from "@/lib/schemas/model-credentials";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

export type ModelKeyDialogProps = {
  provider: ModelCredentialProvider;
  rotating: boolean;
  initialLabel: string;
  onSubmit: (values: ModelKeyFormValues) => Promise<void>;
  onClose: () => void;
};

/**
 * Set or rotate a provider key. The key field is write-only: masked, never
 * pre-filled, not stored anywhere but form state, and cleared after every
 * attempt (and when the dialog unmounts).
 */
export function ModelKeyDialog({
  provider,
  rotating,
  initialLabel,
  onSubmit,
  onClose,
}: ModelKeyDialogProps) {
  const t = useTranslations("adminModelKeys");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const form = useForm<ModelKeyFormValues>({
    resolver: zodResolver(modelKeyFormSchema),
    defaultValues: { api_key: "", label: initialLabel, base_url: "" },
    shouldUnregister: true,
  });
  const close = useCallback(() => onClose(), [onClose]);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });

  const submit = form.handleSubmit(async (values) => {
    setFailure(null);
    try {
      await onSubmit(values);
    } catch (caught) {
      form.setValue("api_key", "");
      if (isReauthCancelledError(caught) || isStepUpCancelledError(caught)) {
        return;
      }
      const reason = knownReason(caught);
      setFailure(
        reason
          ? t(`reasons.${reason}`)
          : t(`errors.${modelKeyErrorKey(caught)}`),
      );
    }
  });

  const errors = form.formState.errors;
  const pending = form.formState.isSubmitting;
  const providerName = t(`providers.${provider}`);
  const inputClass =
    "w-full rounded-lg border border-[#c7c4d8] px-3 py-2 text-sm";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-key-dialog-title"
        className="w-full max-w-md rounded-2xl border border-[#c7c4d8] bg-white p-6 text-[#1b1b24] shadow-xl"
      >
        <h2 id="model-key-dialog-title" className="text-lg font-semibold">
          {rotating
            ? t("dialog.rotateTitle", { provider: providerName })
            : t("dialog.setTitle", { provider: providerName })}
        </h2>
        <p className="mt-1 mb-4 text-sm text-[#464555]">
          {t("dialog.description")}
        </p>
        <form
          onSubmit={(event) => void submit(event)}
          className="space-y-4"
          autoComplete="off"
          noValidate
        >
          <div>
            <label
              htmlFor="model-key-api-key"
              className="mb-1 block text-sm font-medium"
            >
              {t("dialog.apiKey")}
            </label>
            <input
              id="model-key-api-key"
              type="password"
              autoComplete="new-password"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              data-lpignore="true"
              data-1p-ignore="true"
              className={inputClass}
              aria-invalid={errors.api_key ? true : undefined}
              aria-describedby="model-key-api-key-hint"
              {...form.register("api_key")}
            />
            <p
              id="model-key-api-key-hint"
              className="mt-1 text-xs text-[#68647b]"
            >
              {t("dialog.apiKeyHint")}
            </p>
            {errors.api_key ? (
              <p role="alert" className="mt-1 text-xs text-rose-700">
                {t(`validation.${errors.api_key.message}`)}
              </p>
            ) : null}
          </div>
          <div>
            <label
              htmlFor="model-key-label"
              className="mb-1 block text-sm font-medium"
            >
              {t("dialog.label")}
            </label>
            <input
              id="model-key-label"
              type="text"
              autoComplete="off"
              className={inputClass}
              aria-invalid={errors.label ? true : undefined}
              {...form.register("label")}
            />
            {errors.label ? (
              <p role="alert" className="mt-1 text-xs text-rose-700">
                {t(`validation.${errors.label.message}`)}
              </p>
            ) : null}
          </div>
          <div>
            <label
              htmlFor="model-key-base-url"
              className="mb-1 block text-sm font-medium"
            >
              {t("dialog.baseUrl")}
            </label>
            <input
              id="model-key-base-url"
              type="url"
              autoComplete="off"
              className={inputClass}
              placeholder="https://"
              aria-invalid={errors.base_url ? true : undefined}
              {...form.register("base_url")}
            />
            <p className="mt-1 text-xs text-[#68647b]">
              {t("dialog.baseUrlHint")}
            </p>
            {errors.base_url ? (
              <p role="alert" className="mt-1 text-xs text-rose-700">
                {t("validation.baseUrlInvalid")}
              </p>
            ) : null}
          </div>
          {failure ? (
            <p role="alert" className="text-sm text-rose-700">
              {failure}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={close}
              className="rounded-xl border border-[#c7c4d8] px-4 py-2 text-sm font-semibold"
            >
              {t("dialog.cancel")}
            </button>
            <button
              type="submit"
              disabled={pending}
              className="rounded-xl bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
            >
              {pending ? t("dialog.saving") : t("dialog.save")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
