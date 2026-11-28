"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";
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
import { buildEmailSchema } from "@/components/account/ForgotPasswordForm";
import { useHashToken } from "@/components/account/use-hash-token";
import { Link } from "@/i18n/navigation";
import {
  classifyAccountError,
  resendVerificationEmail,
  verifyEmail,
  type AccountError,
} from "@/lib/api/auth-account";

type VerifyState =
  | { status: "verifying" }
  | { status: "verified" }
  | { status: "invalid" }
  | { status: "error"; error: AccountError };

export function ResendVerificationForm() {
  const t = useTranslations("authAccount.verify");
  const common = useTranslations("authAccount.common");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<AccountError | null>(null);
  const form = useForm<{ email: string }>({
    resolver: zodResolver(
      buildEmailSchema({
        required: common("emailRequired"),
        invalid: common("emailInvalid"),
      }),
    ),
    defaultValues: { email: "" },
  });

  async function onSubmit(values: { email: string }) {
    setError(null);
    try {
      await resendVerificationEmail(values.email);
      setSent(true);
    } catch (caught) {
      setError(classifyAccountError(caught));
    }
  }

  if (sent) {
    return <SuccessNotice>{t("resendSent")}</SuccessNotice>;
  }
  return (
    <>
      <form
        className="space-y-4"
        onSubmit={form.handleSubmit(onSubmit)}
        noValidate
      >
        <div>
          <label
            htmlFor="verify-email"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {common("emailLabel")}
          </label>
          <input
            id="verify-email"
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
          {form.formState.isSubmitting
            ? t("resendSubmitting")
            : t("resendSubmit")}
        </button>
      </form>
      <AccountErrorNotice error={error} />
    </>
  );
}

export function VerifyEmailView() {
  const t = useTranslations("authAccount.verify");
  const tokenState = useHashToken();
  const [state, setState] = useState<VerifyState>({ status: "verifying" });
  const submitted = useRef(false);

  useEffect(() => {
    if (tokenState.status !== "found" || submitted.current) return;
    submitted.current = true;
    verifyEmail(tokenState.token)
      .then(() => setState({ status: "verified" }))
      .catch((caught: unknown) => {
        const classified = classifyAccountError(caught);
        setState(
          classified.kind === "invalid_token"
            ? { status: "invalid" }
            : { status: "error", error: classified },
        );
      });
  }, [tokenState]);

  if (tokenState.status === "missing") {
    return (
      <AccountShell>
        <AccountHeading
          title={t("missingTitle")}
          description={t("missingBody")}
        />
        <ResendVerificationForm />
      </AccountShell>
    );
  }

  if (state.status === "verified") {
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

  if (state.status === "invalid") {
    return (
      <AccountShell>
        <AccountHeading
          title={t("invalidTitle")}
          description={t("invalidBody")}
        />
        <ResendVerificationForm />
      </AccountShell>
    );
  }

  return (
    <AccountShell>
      <AccountHeading title={t("title")} />
      {state.status === "error" ? (
        <AccountErrorNotice error={state.error} />
      ) : (
        <p className="text-site-ink-muted text-sm" role="status">
          {t("verifying")}
        </p>
      )}
    </AccountShell>
  );
}
