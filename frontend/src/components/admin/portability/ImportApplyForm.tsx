"use client";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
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
      <Field
        label={t("passphrase")}
        error={errors.passphrase ? t("passphraseRequired") : null}
      >
        <Input
          type="password"
          autoComplete="off"
          {...form.register("passphrase")}
        />
      </Field>
      <Field
        label={t("mappingFile")}
        hint={t("mappingHint")}
        error={mappingInvalid ? t("mappingInvalid") : null}
      >
        <Input
          type="file"
          accept="application/json,.json"
          onChange={(event) => setMappingFile(event.target.files?.[0] ?? null)}
        />
      </Field>
      <Field
        label={t("allowExisting")}
        hint={t("allowExistingHint")}
        error={errors.allowExisting ? t("emailsInvalid") : null}
      >
        <Textarea
          rows={3}
          spellCheck={false}
          {...form.register("allowExisting")}
        />
      </Field>
      <Checkbox
        label={t("sendEmails")}
        {...form.register("sendSetPasswordEmails")}
      />
      <Button type="submit" disabled={pending} variant="primary">
        {pending ? t("applying") : t("apply")}
      </Button>
    </form>
  );
}
