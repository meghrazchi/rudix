"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { isApiClientError } from "@/lib/api/errors";
import { reauthenticate } from "@/lib/api/model-credentials";
import {
  reauthPasswordSchema,
  type ReauthPasswordValues,
} from "@/lib/schemas/model-credentials";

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
  const formId = useId();
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const form = useForm<ReauthPasswordValues>({
    resolver: zodResolver(reauthPasswordSchema),
    defaultValues: { password: "" },
    shouldUnregister: true,
  });
  const close = () => onDone(null);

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

  return (
    <Dialog
      open
      onClose={close}
      title={t("title")}
      description={description ?? t("description")}
      footer={
        <>
          <Button onClick={close}>{t("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={form.formState.isSubmitting}
          >
            {t("confirm")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        onSubmit={(event) => void submit(event)}
        className="space-y-4"
        autoComplete="off"
      >
        <Field
          label={t("passwordLabel")}
          error={form.formState.errors.password ? t("required") : null}
        >
          <Input
            data-overlay-autofocus="true"
            type="password"
            autoComplete="current-password"
            {...form.register("password")}
          />
        </Field>
        {errorKey ? (
          <p role="alert" className="text-app-danger">
            {t(`errors.${errorKey}`)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
