"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import {
  AccountErrorNotice,
  AccountHeading,
  AccountShell,
  FieldError,
  SuccessNotice,
  inputClassName,
  primaryButtonClassName,
} from "@/components/account/AccountShell";
import {
  classifyAccountError,
  requestPasswordReset,
  type AccountError,
} from "@/lib/api/auth-account";

export function buildEmailSchema(messages: {
  required: string;
  invalid: string;
}) {
  return z.object({
    email: z.string().trim().min(1, messages.required).email(messages.invalid),
  });
}

type EmailValues = { email: string };

export function ForgotPasswordForm() {
  const t = useTranslations("authAccount.forgot");
  const common = useTranslations("authAccount.common");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<AccountError | null>(null);
  const form = useForm<EmailValues>({
    resolver: zodResolver(
      buildEmailSchema({
        required: common("emailRequired"),
        invalid: common("emailInvalid"),
      }),
    ),
    defaultValues: { email: "" },
  });

  async function onSubmit(values: EmailValues) {
    setError(null);
    try {
      await requestPasswordReset(values.email);
      setSent(true);
    } catch (caught) {
      setError(classifyAccountError(caught));
    }
  }

  if (sent) {
    return (
      <AccountShell>
        <AccountHeading title={t("successTitle")} />
        <SuccessNotice>{t("successBody")}</SuccessNotice>
      </AccountShell>
    );
  }

  return (
    <AccountShell>
      <AccountHeading title={t("title")} description={t("description")} />
      <form
        className="space-y-4"
        onSubmit={form.handleSubmit(onSubmit)}
        noValidate
      >
        <div>
          <label
            htmlFor="forgot-email"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {common("emailLabel")}
          </label>
          <input
            id="forgot-email"
            type="email"
            autoComplete="email"
            {...form.register("email")}
            className={inputClassName}
          />
          <FieldError message={form.formState.errors.email?.message} />
        </div>
        <button
          type="submit"
          disabled={form.formState.isSubmitting}
          className={primaryButtonClassName}
        >
          {form.formState.isSubmitting ? t("submitting") : t("submit")}
        </button>
      </form>
      <AccountErrorNotice error={error} />
    </AccountShell>
  );
}
