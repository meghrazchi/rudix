"use client";

import { Notice } from "@/components/admin/kit/Notice";
import { Disclosure } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import {
  DATE_SCOPES,
  EXPORT_FORM_DEFAULTS,
  MIN_PASSPHRASE_LENGTH,
  exportFormSchema,
  type ExportFormValues,
} from "@/lib/schemas/org-portability";

const OPTION_FIELDS = [
  "includeObjects",
  "includeVectors",
  "includeGraph",
  "excludeEvaluationResults",
  "strict",
  "freeze",
] as const;

export function FullExportForm({
  pending,
  onSubmit,
}: {
  pending: boolean;
  onSubmit: (values: ExportFormValues) => Promise<boolean>;
}) {
  const t = useTranslations("adminPortability.full");
  const form = useForm<ExportFormValues>({
    resolver: zodResolver(exportFormSchema),
    defaultValues: EXPORT_FORM_DEFAULTS,
    shouldUnregister: false,
  });
  const errors = form.formState.errors;

  const submit = form.handleSubmit(async (values) => {
    let ok = false;
    try {
      ok = await onSubmit(values);
    } finally {
      if (ok) {
        form.reset(EXPORT_FORM_DEFAULTS);
      } else {
        // Never keep a passphrase in form state after a failed submit.
        form.resetField("passphrase", { defaultValue: "" });
        form.resetField("passphraseConfirm", { defaultValue: "" });
      }
    }
  });

  const fieldError = (name: keyof ExportFormValues) => {
    const message = errors[name]?.message;
    return message
      ? t(`form.errors.${message}`, { min: MIN_PASSPHRASE_LENGTH })
      : null;
  };
  const looseError = (name: keyof ExportFormValues) => {
    const message = fieldError(name);
    return message ? (
      <p role="alert" className="text-app-danger text-sm">
        {message}
      </p>
    ) : null;
  };

  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="space-y-5"
      autoComplete="off"
      noValidate
    >
      <Notice tone="warning">{t("form.passphraseWarning")}</Notice>
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label={t("form.passphrase")} error={fieldError("passphrase")}>
          <Input
            type="password"
            autoComplete="new-password"
            {...form.register("passphrase")}
          />
        </Field>
        <Field
          label={t("form.passphraseConfirm")}
          error={fieldError("passphraseConfirm")}
        >
          <Input
            type="password"
            autoComplete="new-password"
            {...form.register("passphraseConfirm")}
          />
        </Field>
      </div>
      <Checkbox label={t("form.understood")} {...form.register("understood")} />
      {looseError("understood")}

      <div className="border-app-border border-b">
        <Disclosure label={t("form.options")}>
          <div className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-2">
              {OPTION_FIELDS.map((name) => (
                <Checkbox
                  key={name}
                  label={t(`form.option.${name}.label`)}
                  description={t(`form.option.${name}.hint`)}
                  {...form.register(name)}
                />
              ))}
            </div>
            <fieldset className="space-y-4">
              <legend className="text-app-ink text-sm font-medium">
                {t("form.dateRange")}
              </legend>
              <p className="text-app-ink-subtle text-sm">
                {t("form.dateRangeHint")}
              </p>
              <div className="grid gap-5 sm:grid-cols-2">
                <Field label={t("form.dateFrom")}>
                  <Input type="date" {...form.register("dateFrom")} />
                </Field>
                <Field label={t("form.dateTo")} error={fieldError("dateTo")}>
                  <Input type="date" {...form.register("dateTo")} />
                </Field>
              </div>
              <div className="flex flex-wrap gap-x-6 gap-y-3">
                {DATE_SCOPES.map((scope) => (
                  <Checkbox
                    key={scope}
                    label={t(`form.scope.${scope}`)}
                    value={scope}
                    {...form.register("dateScopes")}
                  />
                ))}
              </div>
              {looseError("dateScopes")}
            </fieldset>
          </div>
        </Disclosure>
      </div>

      <Button type="submit" disabled={pending} variant="primary">
        {pending ? t("form.submitting") : t("form.submit")}
      </Button>
    </form>
  );
}
