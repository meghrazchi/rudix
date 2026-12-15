"use client";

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
  "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm";
const CHECK = "h-4 w-4 rounded border-slate-300 text-indigo-600";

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
      <p role="alert" className="mt-1 text-xs text-rose-700">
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
        <legend className="mb-2 text-sm font-semibold text-slate-900">
          {t("form.options")}
        </legend>
        {OPTION_FIELDS.map((name) => (
          <label
            key={name}
            className="flex cursor-pointer items-start gap-3 rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-700 hover:border-indigo-300"
          >
            <input
              type="checkbox"
              className={`${CHECK} mt-0.5`}
              {...form.register(name)}
            />
            <span>
              {t(`form.option.${name}.label`)}
              <span className="block text-xs text-slate-500">
                {t(`form.option.${name}.hint`)}
              </span>
            </span>
          </label>
        ))}
      </fieldset>

      <fieldset>
        <legend className="text-sm font-semibold text-slate-900">
          {t("form.dateRange")}
        </legend>
        <p className="text-xs text-slate-500">{t("form.dateRangeHint")}</p>
        <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="text-sm font-medium text-slate-700">
            {t("form.dateFrom")}
            <input
              type="date"
              className={INPUT}
              {...form.register("dateFrom")}
            />
          </label>
          <label className="text-sm font-medium text-slate-700">
            {t("form.dateTo")}
            <input type="date" className={INPUT} {...form.register("dateTo")} />
            {fieldError("dateTo")}
          </label>
        </div>
        <div className="mt-3 flex flex-wrap gap-4">
          {DATE_SCOPES.map((scope) => (
            <label
              key={scope}
              className="flex items-center gap-2 text-sm text-slate-700"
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
        <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">
          {t("form.passphraseWarning")}
        </p>
        <label className="block text-sm font-medium text-slate-700">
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
        <label className="block text-sm font-medium text-slate-700">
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
        <label className="flex items-start gap-3 text-sm text-slate-700">
          <input
            type="checkbox"
            className={`${CHECK} mt-0.5`}
            {...form.register("understood")}
          />
          {t("form.understood")}
        </label>
        {fieldError("understood")}
      </div>

      <button
        type="submit"
        disabled={pending}
        className="inline-flex w-full items-center justify-center rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-indigo-300"
      >
        {pending ? t("form.submitting") : t("form.submit")}
      </button>
    </form>
  );
}
