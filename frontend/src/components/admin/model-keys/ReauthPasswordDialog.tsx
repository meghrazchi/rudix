"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useCallback, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import { isApiClientError } from "@/lib/api/errors";
import { reauthenticate } from "@/lib/api/model-credentials";
import {
  reauthPasswordSchema,
  type ReauthPasswordValues,
} from "@/lib/schemas/model-credentials";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

function failureKey(error: unknown): string {
  if (!isApiClientError(error)) return "generic";
  if (error.code === "invalid_password") return "invalid";
  if (error.status === 423) return "locked";
  if (error.status === 429) return "rateLimited";
  if (error.code === "reauth_unavailable") return "unavailable";
  return "generic";
}

/** Asks for the account password and returns a single-use re-auth token. */
export function ReauthPasswordDialog({
  onDone,
  description,
}: {
  onDone: (token: string | null) => void;
  description?: string;
}) {
  const t = useTranslations("adminModelKeys.reauth");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const form = useForm<ReauthPasswordValues>({
    resolver: zodResolver(reauthPasswordSchema),
    defaultValues: { password: "" },
    shouldUnregister: true,
  });
  const close = useCallback(() => onDone(null), [onDone]);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });

  const submit = form.handleSubmit(async ({ password }) => {
    setErrorKey(null);
    try {
      const result = await reauthenticate(password);
      onDone(result.reauth_token);
    } catch (caught) {
      setErrorKey(failureKey(caught));
      form.reset({ password: "" });
    }
  });

  const pending = form.formState.isSubmitting;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-keys-reauth-title"
        className="w-full max-w-sm rounded-2xl border border-[#c7c4d8] bg-white p-6 text-[#1b1b24] shadow-xl"
      >
        <h2 id="model-keys-reauth-title" className="text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="mt-1 mb-4 text-sm text-[#464555]">
          {description ?? t("description")}
        </p>
        <form
          onSubmit={(event) => void submit(event)}
          className="space-y-4"
          autoComplete="off"
        >
          <div>
            <label
              htmlFor="model-keys-reauth-password"
              className="mb-1 block text-sm font-medium"
            >
              {t("passwordLabel")}
            </label>
            <input
              id="model-keys-reauth-password"
              type="password"
              autoComplete="current-password"
              className="w-full rounded-lg border border-[#c7c4d8] px-3 py-2 text-sm"
              aria-invalid={form.formState.errors.password ? true : undefined}
              {...form.register("password")}
            />
            {form.formState.errors.password ? (
              <p role="alert" className="mt-1 text-xs text-rose-700">
                {t("required")}
              </p>
            ) : null}
          </div>
          {errorKey ? (
            <p role="alert" className="text-sm text-rose-700">
              {t(`errors.${errorKey}`)}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={close}
              className="rounded-xl border border-[#c7c4d8] px-4 py-2 text-sm font-semibold"
            >
              {t("cancel")}
            </button>
            <button
              type="submit"
              disabled={pending}
              className="rounded-xl bg-[#3525cd] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
            >
              {pending ? t("confirming") : t("confirm")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
