"use client";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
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
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-keys-reauth-title"
        className="border-app-border bg-app-surface text-app-ink w-full max-w-sm rounded-lg border p-6"
      >
        <h2 id="model-keys-reauth-title" className="text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="text-app-ink mt-1 mb-4 text-sm">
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
            <Input
              id="model-keys-reauth-password"
              type="password"
              autoComplete="current-password"
              aria-invalid={form.formState.errors.password ? true : undefined}
              {...form.register("password")}
            />
            {form.formState.errors.password ? (
              <p role="alert" className="text-app-danger mt-1 text-[13px]">
                {t("required")}
              </p>
            ) : null}
          </div>
          {errorKey ? (
            <p role="alert" className="text-app-danger text-sm">
              {t(`errors.${errorKey}`)}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button onClick={close}>{t("cancel")}</Button>
            <Button type="submit" disabled={pending} variant="primary">
              {pending ? t("confirming") : t("confirm")}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
