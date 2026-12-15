"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import {
  importApplyFormSchema,
  importMappingSchema,
  parseEmailList,
  type ImportApplyFormValues,
} from "@/lib/schemas/org-portability";
import type { ImportApplyRequest } from "@/lib/api/org-portability";

const INPUT =
  "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm";

async function readMapping(
  file: File,
): Promise<Record<string, unknown> | null> {
  try {
    const parsed = importMappingSchema.safeParse(JSON.parse(await file.text()));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

export function ImportApplyForm({
  pending,
  onSubmit,
}: {
  pending: boolean;
  onSubmit: (body: ImportApplyRequest) => Promise<void>;
}) {
  const t = useTranslations("adminPortability.full.import.apply");
  const [mappingFile, setMappingFile] = useState<File | null>(null);
  const [mappingInvalid, setMappingInvalid] = useState(false);
  const form = useForm<ImportApplyFormValues>({
    resolver: zodResolver(importApplyFormSchema),
    defaultValues: {
      passphrase: "",
      allowExisting: "",
      sendSetPasswordEmails: false,
    },
  });
  const errors = form.formState.errors;

  const submit = form.handleSubmit(async (values) => {
    setMappingInvalid(false);
    let mapping: Record<string, unknown> | null = null;
    if (mappingFile) {
      mapping = await readMapping(mappingFile);
      if (!mapping) {
        setMappingInvalid(true);
        return;
      }
    }
    try {
      await onSubmit({
        passphrase: values.passphrase,
        mapping,
        allow_existing: parseEmailList(values.allowExisting),
        send_set_password_emails: values.sendSetPasswordEmails,
      });
    } finally {
      form.reset();
    }
  });

  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="space-y-4"
      noValidate
    >
      <p className="text-sm text-slate-600">{t("description")}</p>
      <label className="block text-sm font-medium text-slate-700">
        {t("passphrase")}
        <input
          type="password"
          autoComplete="off"
          className={INPUT}
          aria-invalid={errors.passphrase ? true : undefined}
          {...form.register("passphrase")}
        />
        {errors.passphrase ? (
          <span role="alert" className="mt-1 block text-xs text-rose-700">
            {t("passphraseRequired")}
          </span>
        ) : null}
      </label>
      <label className="block text-sm font-medium text-slate-700">
        {t("mappingFile")}
        <input
          type="file"
          accept="application/json,.json"
          onChange={(event) => setMappingFile(event.target.files?.[0] ?? null)}
          className="mt-1 block w-full text-sm"
        />
        <span className="mt-1 block text-xs font-normal text-slate-500">
          {t("mappingHint")}
        </span>
      </label>
      {mappingInvalid ? (
        <p role="alert" className="text-sm text-rose-700">
          {t("mappingInvalid")}
        </p>
      ) : null}
      <label className="block text-sm font-medium text-slate-700">
        {t("allowExisting")}
        <textarea
          rows={3}
          spellCheck={false}
          className={INPUT}
          {...form.register("allowExisting")}
        />
        <span className="mt-1 block text-xs font-normal text-slate-500">
          {t("allowExistingHint")}
        </span>
        {errors.allowExisting ? (
          <span role="alert" className="mt-1 block text-xs text-rose-700">
            {t("emailsInvalid")}
          </span>
        ) : null}
      </label>
      <label className="flex items-start gap-3 text-sm text-slate-700">
        <input
          type="checkbox"
          className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600"
          {...form.register("sendSetPasswordEmails")}
        />
        {t("sendEmails")}
      </label>
      <button
        type="submit"
        disabled={pending}
        className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:bg-indigo-300"
      >
        {pending ? t("applying") : t("apply")}
      </button>
    </form>
  );
}
