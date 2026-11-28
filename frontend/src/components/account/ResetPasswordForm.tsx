"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { useForm } from "react-hook-form";

import {
  AccountErrorNotice,
  AccountHeading,
  AccountShell,
  FieldError,
  SuccessNotice,
  inputClassName,
  primaryButtonClassName,
  primaryLinkClassName,
} from "@/components/account/AccountShell";
import {
  buildNewPasswordSchema,
  type NewPasswordValues,
} from "@/components/account/password-schema";
import { useHashToken } from "@/components/account/use-hash-token";
import { Link } from "@/i18n/navigation";
import {
  classifyAccountError,
  resetPassword,
  type AccountError,
  type PasswordViolationCode,
} from "@/lib/api/auth-account";

type View = "form" | "success" | "invalid";

export function ResetPasswordForm() {
  const t = useTranslations("authAccount.reset");
  const common = useTranslations("authAccount.common");
  const violationText = useTranslations("authAccount.violations");
  const tokenState = useHashToken();
  const [view, setView] = useState<View>("form");
  const [error, setError] = useState<AccountError | null>(null);
  const [violations, setViolations] = useState<PasswordViolationCode[]>([]);
  const [showPassword, setShowPassword] = useState(false);
  const form = useForm<NewPasswordValues>({
    resolver: zodResolver(
      buildNewPasswordSchema({
        required: t("passwordRequired"),
        minLength: t("passwordMinLength"),
        maxLength: t("passwordMaxLength"),
        mismatch: t("mismatch"),
      }),
    ),
    defaultValues: { password: "", confirm: "" },
  });

  if (tokenState.status === "reading") {
    return (
      <AccountShell>
        <p className="text-site-ink-muted text-sm" role="status">
          {common("loading")}
        </p>
      </AccountShell>
    );
  }

  if (tokenState.status === "missing" || view === "invalid") {
    return (
      <AccountShell>
        <AccountHeading
          title={t("invalidTitle")}
          description={t("invalidBody")}
        />
        <Link href="/forgot-password" className={primaryLinkClassName}>
          {t("requestNewLink")}
        </Link>
      </AccountShell>
    );
  }

  if (view === "success") {
    return (
      <AccountShell footer={false}>
        <AccountHeading title={t("successTitle")} />
        <SuccessNotice>{t("successBody")}</SuccessNotice>
        <div className="mt-6">
          <Link href="/login" className={primaryLinkClassName}>
            {t("signIn")}
          </Link>
        </div>
      </AccountShell>
    );
  }

  const token = tokenState.token;

  async function onSubmit(values: NewPasswordValues) {
    setError(null);
    setViolations([]);
    try {
      await resetPassword(token, values.password);
      setView("success");
    } catch (caught) {
      const classified = classifyAccountError(caught);
      if (classified.kind === "invalid_token") {
        setView("invalid");
      } else if (classified.kind === "policy") {
        setViolations(classified.violations);
      } else {
        setError(classified);
      }
    }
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
            htmlFor="reset-password"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {t("newPassword")}
          </label>
          <div className="relative">
            <input
              id="reset-password"
              type={showPassword ? "text" : "password"}
              autoComplete="new-password"
              {...form.register("password")}
              className={`${inputClassName} pr-24`}
            />
            <button
              type="button"
              onClick={() => setShowPassword((value) => !value)}
              className="text-site-ink-muted absolute top-1/2 right-2.5 -translate-y-1/2 text-xs font-semibold"
            >
              {showPassword ? common("hidePassword") : common("showPassword")}
            </button>
          </div>
          <FieldError message={form.formState.errors.password?.message} />
        </div>
        <div>
          <label
            htmlFor="reset-confirm"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {t("confirmPassword")}
          </label>
          <input
            id="reset-confirm"
            type={showPassword ? "text" : "password"}
            autoComplete="new-password"
            {...form.register("confirm")}
            className={inputClassName}
          />
          <FieldError message={form.formState.errors.confirm?.message} />
        </div>
        {violations.length > 0 ? (
          <div
            role="alert"
            className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-300"
          >
            <p>{t("policyFailed")}</p>
            <ul className="mt-1 list-disc ps-5">
              {violations.map((code) => (
                <li key={code}>{violationText(code)}</li>
              ))}
            </ul>
          </div>
        ) : null}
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
