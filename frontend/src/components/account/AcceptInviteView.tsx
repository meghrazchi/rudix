"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useSearchParams, useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { Suspense, useState } from "react";
import { useForm } from "react-hook-form";

import {
  AccountErrorNotice,
  AccountHeading,
  AccountShell,
  FieldError,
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
  type AccountError,
  type PasswordViolationCode,
} from "@/lib/api/auth-account";
import { isApiClientError } from "@/lib/api/errors";
import { acceptInvitation } from "@/lib/api/team-invitations";
import { writeSessionToStorage } from "@/lib/auth-session";

type PageState =
  | { status: "form" }
  | {
      status: "success" | "existing";
      orgName: string | null;
      role: string;
    }
  | { status: "already_accepted" }
  | { status: "expired" }
  | { status: "revoked" }
  | { status: "invalid" }
  | { status: "error"; error: AccountError };

const TERMINAL_STATES = {
  already_accepted: ["alreadyTitle", "alreadyBody", true],
  expired: ["expiredTitle", "expiredBody", false],
  revoked: ["revokedTitle", "revokedBody", false],
  invalid: ["invalidTitle", "invalidBody", false],
} as const;

function stateForError(error: unknown): PageState {
  if (isApiClientError(error)) {
    if (error.status === 409) return { status: "already_accepted" };
    if (error.status === 410) {
      return {
        status: error.message.toLowerCase().includes("revoked")
          ? "revoked"
          : "expired",
      };
    }
    if (error.status === 404) return { status: "invalid" };
  }
  return { status: "error", error: classifyAccountError(error) };
}

function TerminalNotice({ kind }: { kind: keyof typeof TERMINAL_STATES }) {
  const t = useTranslations("authAccount.invite");
  const [title, body, signIn] = TERMINAL_STATES[kind];
  return (
    <AccountShell label={t("label")} footer={!signIn}>
      <AccountHeading title={t(title)} description={t(body)} />
      {signIn ? (
        <Link href="/login" className={primaryLinkClassName}>
          {t("signIn")}
        </Link>
      ) : null}
    </AccountShell>
  );
}

function AcceptInviteContent() {
  const hash = useHashToken();
  // Links of invitations sent before the token moved to the fragment.
  const earlierToken = useSearchParams().get("token");
  const token = hash.status === "found" ? hash.token : earlierToken;
  if (token) return <AcceptInviteForm token={token} />;
  if (hash.status === "reading") return <AcceptInviteFallback />;
  return <TerminalNotice kind="invalid" />;
}

function AcceptInviteForm({ token }: { token: string }) {
  const t = useTranslations("authAccount.invite");
  const common = useTranslations("authAccount.common");
  const violationText = useTranslations("authAccount.violations");
  const router = useRouter();

  const [pageState, setPageState] = useState<PageState>({ status: "form" });
  const [violations, setViolations] = useState<PasswordViolationCode[]>([]);
  const [showPassword, setShowPassword] = useState(false);
  const [loggingIn, setLoggingIn] = useState(false);

  const form = useForm<NewPasswordValues>({
    resolver: zodResolver(
      buildNewPasswordSchema({
        required: t("passwordMinLength"),
        minLength: t("passwordMinLength"),
        maxLength: t("passwordMaxLength"),
        mismatch: t("mismatch"),
      }),
    ),
    defaultValues: { password: "", confirm: "" },
  });

  async function handleSubmit(values: NewPasswordValues) {
    setViolations([]);
    let data;
    try {
      data = await acceptInvitation(token, values.password);
    } catch (error: unknown) {
      const classified = classifyAccountError(error);
      if (classified.kind === "policy") {
        setViolations(classified.violations);
        return;
      }
      setPageState(stateForError(error));
      return;
    }

    if (data.existing_account) {
      // The account kept its own password: the one typed here is not valid.
      setPageState({
        status: "existing",
        orgName: data.organization_name,
        role: data.role,
      });
      return;
    }

    setLoggingIn(true);
    try {
      // Loaded on demand: keeps the sign-in client out of the first load
      // (auth pages bundle budget).
      const { startLoginSession } = await import("@/lib/auth-login");
      const session = await startLoginSession({
        email: data.email,
        password: values.password,
      });
      writeSessionToStorage(session);
      router.replace("/chat");
      return;
    } catch {
      // Sign-in failed (for example verification is still pending): show
      // success so the user can sign in manually.
      setLoggingIn(false);
    }
    setPageState({
      status: "success",
      orgName: data.organization_name,
      role: data.role,
    });
  }

  if (pageState.status === "success" || pageState.status === "existing") {
    const existing = pageState.status === "existing";
    const values = {
      organization: pageState.orgName ?? "",
      role: pageState.role,
    };
    const body = existing
      ? pageState.orgName
        ? t("existingBody", values)
        : t("existingBodyNoOrganization")
      : pageState.orgName
        ? t("successBody", values)
        : t("successBodyNoOrganization", values);
    return (
      <AccountShell label={t("label")} footer={false}>
        <AccountHeading
          title={existing ? t("existingTitle") : t("successTitle")}
          description={body}
        />
        <Link href="/login" className={primaryLinkClassName}>
          {existing ? t("signIn") : t("signInToContinue")}
        </Link>
      </AccountShell>
    );
  }

  if (pageState.status in TERMINAL_STATES) {
    return (
      <TerminalNotice kind={pageState.status as keyof typeof TERMINAL_STATES} />
    );
  }

  if (pageState.status === "error") {
    return (
      <AccountShell label={t("label")}>
        <AccountHeading title={t("errorTitle")} description={t("errorBody")} />
        <AccountErrorNotice error={pageState.error} />
      </AccountShell>
    );
  }

  return (
    <AccountShell label={t("label")} footer={false}>
      <AccountHeading title={t("title")} description={t("description")} />
      <form
        onSubmit={form.handleSubmit(handleSubmit)}
        className="space-y-4"
        noValidate
      >
        <div>
          <label
            htmlFor="invite-password"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {t("password")}
          </label>
          <div className="relative">
            <input
              id="invite-password"
              type={showPassword ? "text" : "password"}
              placeholder={t("passwordPlaceholder")}
              autoComplete="new-password"
              {...form.register("password")}
              className={`${inputClassName} pe-24`}
            />
            <button
              type="button"
              onClick={() => setShowPassword((value) => !value)}
              className="text-site-ink-muted absolute end-2.5 top-1/2 -translate-y-1/2 text-xs font-semibold"
            >
              {showPassword ? common("hidePassword") : common("showPassword")}
            </button>
          </div>
          <FieldError message={form.formState.errors.password?.message} />
        </div>
        <div>
          <label
            htmlFor="invite-confirm"
            className="text-site-ink-muted mb-1 block text-xs font-medium"
          >
            {t("confirm")}
          </label>
          <input
            id="invite-confirm"
            type={showPassword ? "text" : "password"}
            placeholder={t("confirmPlaceholder")}
            autoComplete="new-password"
            {...form.register("confirm")}
            className={inputClassName}
          />
          <FieldError message={form.formState.errors.confirm?.message} />
        </div>
        {violations.length > 0 ? (
          <ul
            role="alert"
            className="list-disc rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 ps-8 text-sm text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-300"
          >
            {violations.map((code) => (
              <li key={code}>{violationText(code)}</li>
            ))}
          </ul>
        ) : null}
        <button
          type="submit"
          disabled={form.formState.isSubmitting || loggingIn}
          className={`${primaryButtonClassName} mt-2`}
        >
          {form.formState.isSubmitting
            ? t("submitting")
            : loggingIn
              ? t("signingIn")
              : t("submit")}
        </button>
      </form>
    </AccountShell>
  );
}

function AcceptInviteFallback() {
  const common = useTranslations("authAccount.common");
  return (
    <AccountShell footer={false}>
      <p className="text-site-ink-muted text-sm">{common("loading")}</p>
    </AccountShell>
  );
}

export function AcceptInviteView() {
  return (
    <Suspense fallback={<AcceptInviteFallback />}>
      <AcceptInviteContent />
    </Suspense>
  );
}
