"use client";

import { Button } from "@/components/ui/Button";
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

const INPUT =
  "mt-1 w-full rounded-lg border border-app-border px-3 py-2 text-sm";
const CHECK = "h-4 w-4 rounded border-app-border text-app-accent";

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

  function fieldError(name: keyof ExportFormValues) {
    const message = errors[name]?.message;
    return message ? (
      <p role="alert" className="text-app-danger mt-1 text-[13px]">
        {t(`form.errors.${message}`, { min: MIN_PASSPHRASE_LENGTH })}
      </p>
    ) : null;
  }

  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="space-y-5"
      autoComplete="off"
      noValidate
    >
      <fieldset className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <legend className="text-app-ink mb-2 text-sm font-semibold">
          {t("form.options")}
        </legend>
        {OPTION_FIELDS.map((name) => (
          <label
            key={name}
            className="border-app-border text-app-ink hover:border-app-border flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2 text-sm"
          >
            <input
              type="checkbox"
              className={`${CHECK} mt-0.5`}
              {...form.register(name)}
            />
            <span>
              {t(`form.option.${name}.label`)}
              <span className="text-app-ink-subtle block text-[13px]">
                {t(`form.option.${name}.hint`)}
              </span>
            </span>
          </label>
        ))}
      </fieldset>

      <fieldset>
        <legend className="text-app-ink text-sm font-semibold">
          {t("form.dateRange")}
        </legend>
        <p className="text-app-ink-subtle text-[13px]">
          {t("form.dateRangeHint")}
        </p>
        <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="text-app-ink text-sm font-medium">
            {t("form.dateFrom")}
            <input
              type="date"
              className={INPUT}
              {...form.register("dateFrom")}
            />
          </label>
          <label className="text-app-ink text-sm font-medium">
            {t("form.dateTo")}
            <input type="date" className={INPUT} {...form.register("dateTo")} />
            {fieldError("dateTo")}
          </label>
        </div>
        <div className="mt-3 flex flex-wrap gap-4">
          {DATE_SCOPES.map((scope) => (
            <label
              key={scope}
              className="text-app-ink flex items-center gap-2 text-sm"
            >
              <input
                type="checkbox"
                value={scope}
                className={CHECK}
                {...form.register("dateScopes")}
              />
              {t(`form.scope.${scope}`)}
            </label>
          ))}
        </div>
        {fieldError("dateScopes")}
      </fieldset>

      <div className="space-y-3">
        <p className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border px-3 py-2 text-sm">
          {t("form.passphraseWarning")}
        </p>
        <label className="text-app-ink block text-sm font-medium">
          {t("form.passphrase")}
          <input
            type="password"
            autoComplete="new-password"
            className={INPUT}
            aria-invalid={errors.passphrase ? true : undefined}
            {...form.register("passphrase")}
          />
          {fieldError("passphrase")}
        </label>
        <label className="text-app-ink block text-sm font-medium">
          {t("form.passphraseConfirm")}
          <input
            type="password"
            autoComplete="new-password"
            className={INPUT}
            aria-invalid={errors.passphraseConfirm ? true : undefined}
            {...form.register("passphraseConfirm")}
          />
          {fieldError("passphraseConfirm")}
        </label>
        <label className="text-app-ink flex items-start gap-3 text-sm">
          <input
            type="checkbox"
            className={`${CHECK} mt-0.5`}
            {...form.register("understood")}
          />
          {t("form.understood")}
        </label>
        {fieldError("understood")}
      </div>

      <Button
        type="submit"
        disabled={pending}
        variant="primary"
        className="w-full"
      >
        {pending ? t("form.submitting") : t("form.submit")}
      </Button>
    </form>
  );
}
