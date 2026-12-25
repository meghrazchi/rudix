"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import {
  knownReason,
  modelKeyErrorKey,
} from "@/components/admin/model-keys/errors";
import { isReauthCancelledError } from "@/components/admin/model-keys/useReauth";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import {
  modelKeyFormSchema,
  type ModelCredentialProvider,
  type ModelKeyFormValues,
} from "@/lib/schemas/model-credentials";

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
  const formId = useId();
  const [failure, setFailure] = useState<string | null>(null);
  const form = useForm<ModelKeyFormValues>({
    resolver: zodResolver(modelKeyFormSchema),
    defaultValues: { api_key: "", label: initialLabel, base_url: "" },
    shouldUnregister: true,
  });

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

  const { errors, isSubmitting } = form.formState;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t(rotating ? "dialog.rotateTitle" : "dialog.setTitle", {
        provider: t(`providers.${provider}`),
      })}
      description={t("dialog.description")}
      footer={
        <>
          <Button onClick={onClose}>{t("dialog.cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={isSubmitting}
          >
            {t("dialog.save")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        onSubmit={(event) => void submit(event)}
        className="space-y-5"
        autoComplete="off"
        noValidate
      >
        <Field
          label={t("dialog.apiKey")}
          hint={t("dialog.apiKeyHint")}
          error={
            errors.api_key ? t(`validation.${errors.api_key.message}`) : null
          }
        >
          <Input
            data-overlay-autofocus="true"
            type="password"
            dir="ltr"
            autoComplete="new-password"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            data-lpignore="true"
            data-1p-ignore="true"
            {...form.register("api_key")}
          />
        </Field>
        <Field
          label={t("dialog.label")}
          hint={t("dialog.labelHint")}
          error={errors.label ? t(`validation.${errors.label.message}`) : null}
        >
          <Input autoComplete="off" {...form.register("label")} />
        </Field>
        <Field
          label={t("dialog.baseUrl")}
          hint={t("dialog.baseUrlHint")}
          error={errors.base_url ? t("validation.baseUrlInvalid") : null}
        >
          <Input
            type="url"
            dir="ltr"
            autoComplete="off"
            placeholder="https://"
            {...form.register("base_url")}
          />
        </Field>
        {failure ? (
          <p role="alert" className="text-app-danger">
            {failure}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
