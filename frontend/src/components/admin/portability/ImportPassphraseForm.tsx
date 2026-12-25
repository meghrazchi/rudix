"use client";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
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
      <p className="text-app-ink-muted text-sm">{t("validateDescription")}</p>
      <Field
        label={t("passphrase")}
        error={
          form.formState.errors.passphrase ? t("passphraseRequired") : null
        }
      >
        <Input
          type="password"
          autoComplete="off"
          {...form.register("passphrase")}
        />
      </Field>
      <Button type="submit" disabled={pending} variant="primary">
        {pending ? t("validating") : t("validate")}
      </Button>
    </form>
  );
}
