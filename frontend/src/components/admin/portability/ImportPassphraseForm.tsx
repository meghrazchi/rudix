"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import {
  importPassphraseSchema,
  type ImportPassphraseValues,
} from "@/lib/schemas/org-portability";

/** Asks for the archive passphrase; the value is cleared once it was sent. */
export function ImportPassphraseForm({
  pending,
  onSubmit,
}: {
  pending: boolean;
  onSubmit: (values: ImportPassphraseValues) => Promise<void>;
}) {
  const t = useTranslations("adminPortability.full.import");
  const form = useForm<ImportPassphraseValues>({
    resolver: zodResolver(importPassphraseSchema),
    defaultValues: { passphrase: "" },
  });
  const submit = form.handleSubmit(async (values) => {
    try {
      await onSubmit(values);
    } finally {
      form.reset({ passphrase: "" });
    }
  });
  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="space-y-4"
      noValidate
    >
      <p className="text-sm text-slate-600">{t("validateDescription")}</p>
      <label className="block text-sm font-medium text-slate-700">
        {t("passphrase")}
        <input
          type="password"
          autoComplete="off"
          className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
          aria-invalid={form.formState.errors.passphrase ? true : undefined}
          {...form.register("passphrase")}
        />
        {form.formState.errors.passphrase ? (
          <span role="alert" className="mt-1 block text-xs text-rose-700">
            {t("passphraseRequired")}
          </span>
        ) : null}
      </label>
      <button
        type="submit"
        disabled={pending}
        className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:bg-indigo-300"
      >
        {pending ? t("validating") : t("validate")}
      </button>
    </form>
  );
}
