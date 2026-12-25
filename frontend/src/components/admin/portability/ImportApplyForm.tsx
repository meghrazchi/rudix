"use client";

import { Button } from "@/components/ui/Button";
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
  "mt-1 w-full rounded-lg border border-app-border px-3 py-2 text-sm";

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
      <p className="text-app-ink-muted text-sm">{t("description")}</p>
      <label className="text-app-ink block text-sm font-medium">
        {t("passphrase")}
        <input
          type="password"
          autoComplete="off"
          className={INPUT}
          aria-invalid={errors.passphrase ? true : undefined}
          {...form.register("passphrase")}
        />
        {errors.passphrase ? (
          <span role="alert" className="text-app-danger mt-1 block text-[13px]">
            {t("passphraseRequired")}
          </span>
        ) : null}
      </label>
      <label className="text-app-ink block text-sm font-medium">
        {t("mappingFile")}
        <input
          type="file"
          accept="application/json,.json"
          onChange={(event) => setMappingFile(event.target.files?.[0] ?? null)}
          className="mt-1 block w-full text-sm"
        />
        <span className="text-app-ink-subtle mt-1 block text-[13px] font-normal">
          {t("mappingHint")}
        </span>
      </label>
      {mappingInvalid ? (
        <p role="alert" className="text-app-danger text-sm">
          {t("mappingInvalid")}
        </p>
      ) : null}
      <label className="text-app-ink block text-sm font-medium">
        {t("allowExisting")}
        <textarea
          rows={3}
          spellCheck={false}
          className={INPUT}
          {...form.register("allowExisting")}
        />
        <span className="text-app-ink-subtle mt-1 block text-[13px] font-normal">
          {t("allowExistingHint")}
        </span>
        {errors.allowExisting ? (
          <span role="alert" className="text-app-danger mt-1 block text-[13px]">
            {t("emailsInvalid")}
          </span>
        ) : null}
      </label>
      <label className="text-app-ink flex items-start gap-3 text-sm">
        <input
          type="checkbox"
          className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
          {...form.register("sendSetPasswordEmails")}
        />
        {t("sendEmails")}
      </label>
      <Button type="submit" disabled={pending} variant="primary">
        {pending ? t("applying") : t("apply")}
      </Button>
    </form>
  );
}
