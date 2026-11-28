"use client";

import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

import { RecoveryCodesPanel } from "@/components/auth/RecoveryCodesPanel";
import { TotpEnrolmentPanel } from "@/components/auth/TotpEnrolmentPanel";
import { SectionHeader } from "@/components/settings/security/securityShared";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { isApiClientError } from "@/lib/api/errors";
import {
  MFA_STATUS_QUERY_KEY,
  confirmTotpEnrolment,
  disableTotp,
  getMfaStatus,
  regenerateRecoveryCodes,
  startTotpEnrolment,
  type MfaEnrollResponse,
} from "@/lib/api/mfa";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

const passwordSchema = z.object({ password: z.string().min(1) });
type PasswordValues = z.infer<typeof passwordSchema>;

type Stage =
  | { kind: "idle" }
  | { kind: "password" }
  | { kind: "enrolling"; enrolment: MfaEnrollResponse }
  | { kind: "codes"; codes: string[] };

function messageKey(error: unknown): string {
  if (!isApiClientError(error)) return "settings.failed";
  if (error.code === "invalid_password") return "settings.invalidPassword";
  if (error.code === "invalid_mfa_code") return "challenge.invalidCode";
  if (error.code === "mfa_required_by_policy")
    return "settings.requiredByPolicy";
  if (error.code === "invalid_or_expired_token") return "challenge.expired";
  return "settings.failed";
}

/** Settings: TOTP status, enrolment, recovery codes, and turning it off. */
export function MfaSection() {
  const t = useTranslations("authMfa");
  const queryClient = useQueryClient();
  const { runWithStepUp, stepUpDialog } = useStepUp();
  const [stage, setStage] = useState<Stage>({ kind: "idle" });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { password: "" },
  });

  const statusQuery = useQuery({
    queryKey: MFA_STATUS_QUERY_KEY,
    queryFn: getMfaStatus,
    retry: false,
  });

  function fail(caught: unknown): void {
    if (isStepUpCancelledError(caught)) return;
    setError(t(messageKey(caught)));
  }

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: MFA_STATUS_QUERY_KEY });

  const enroll = useMutation({
    mutationFn: (values: PasswordValues) => startTotpEnrolment(values.password),
    onSuccess: (enrolment) => {
      form.reset({ password: "" });
      setStage({ kind: "enrolling", enrolment });
    },
    onError: fail,
  });
  const confirm = useMutation({
    mutationFn: (code: string) => confirmTotpEnrolment(code),
    onSuccess: (result) => {
      setStage({ kind: "codes", codes: result.recovery_codes });
      void refresh();
    },
    onError: fail,
  });
  const regenerate = useMutation({
    mutationFn: () => runWithStepUp(() => regenerateRecoveryCodes()),
    onSuccess: (result) => {
      setStage({ kind: "codes", codes: result.recovery_codes });
      void refresh();
    },
    onError: fail,
  });
  const disable = useMutation({
    mutationFn: () => runWithStepUp(() => disableTotp()),
    onSuccess: () => {
      setNotice(t("settings.disabled"));
      void refresh();
    },
    onError: fail,
  });

  const status = statusQuery.data;
  const button =
    "rounded-xl border border-[#c7c4d8] px-4 py-2 text-sm font-semibold text-[#3525cd] hover:bg-[#f5f3ff] disabled:opacity-60";

  let body: React.ReactNode;
  if (statusQuery.isLoading) {
    body = <LoadingState compact title={t("settings.loading")} />;
  } else if (statusQuery.isError || !status) {
    body = (
      <ErrorState
        compact
        error={statusQuery.error}
        description={t("settings.loadFailed")}
        onRetry={() => void statusQuery.refetch()}
      />
    );
  } else if (!status.enabled) {
    body = (
      <p className="text-sm text-[#777587]">{t("settings.unavailable")}</p>
    );
  } else if (stage.kind === "codes") {
    body = (
      <RecoveryCodesPanel
        codes={stage.codes}
        onContinue={() => setStage({ kind: "idle" })}
      />
    );
  } else if (stage.kind === "enrolling") {
    body = (
      <TotpEnrolmentPanel
        enrolment={stage.enrolment}
        pending={confirm.isPending}
        error={error}
        onConfirm={(code) => {
          setError(null);
          confirm.mutate(code);
        }}
      />
    );
  } else if (stage.kind === "password") {
    body = (
      <form
        className="space-y-3"
        onSubmit={form.handleSubmit((values) => {
          setError(null);
          enroll.mutate(values);
        })}
      >
        <p className="text-sm text-[#464555]">{t("settings.passwordPrompt")}</p>
        <label className="block" htmlFor="mfa-password">
          <span className="mb-1 block text-xs font-medium text-[#464555]">
            {t("settings.passwordLabel")}
          </span>
          <input
            id="mfa-password"
            type="password"
            autoComplete="current-password"
            {...form.register("password")}
            className="h-10 w-full rounded-xl border border-[#c7c4d8] px-3 text-sm"
          />
        </label>
        {error ? (
          <p role="alert" className="text-sm text-rose-700">
            {error}
          </p>
        ) : null}
        <div className="flex gap-2">
          <button type="submit" disabled={enroll.isPending} className={button}>
            {t("settings.continue")}
          </button>
          <button
            type="button"
            onClick={() => setStage({ kind: "idle" })}
            className={button}
          >
            {t("settings.cancel")}
          </button>
        </div>
      </form>
    );
  } else if (status.enrolled) {
    body = (
      <div className="space-y-3">
        <p className="text-sm text-[#464555]">
          {t("settings.remaining", { count: status.recovery_codes_remaining })}
        </p>
        {error ? (
          <p role="alert" className="text-sm text-rose-700">
            {error}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={regenerate.isPending}
            onClick={() => {
              setError(null);
              regenerate.mutate();
            }}
            className={button}
          >
            {t("settings.regenerate")}
          </button>
          <button
            type="button"
            disabled={disable.isPending}
            onClick={() => {
              setError(null);
              if (window.confirm(t("settings.disableConfirm"))) {
                disable.mutate();
              }
            }}
            className={button}
          >
            {t("settings.disable")}
          </button>
        </div>
      </div>
    );
  } else {
    body = (
      <div className="space-y-3">
        {notice ? (
          <p role="status" className="text-sm text-[#464555]">
            {notice}
          </p>
        ) : null}
        <button
          type="button"
          onClick={() => {
            setError(null);
            setNotice(null);
            setStage({ kind: "password" });
          }}
          className={button}
        >
          {t("settings.enable")}
        </button>
      </div>
    );
  }

  return (
    <section
      className="rounded-2xl border border-[#c7c4d8] bg-white p-6"
      aria-label={t("settings.title")}
    >
      <SectionHeader
        icon={ShieldCheck}
        title={t("settings.title")}
        badge={
          status?.enabled ? (
            <span
              data-testid="mfa-status"
              className="rounded-full border border-[#c7c4d8] px-2 py-0.5 text-xs font-semibold"
            >
              {status.enrolled
                ? t("settings.statusOn")
                : t("settings.statusOff")}
            </span>
          ) : null
        }
      />
      <p className="mb-4 text-sm text-[#464555]">{t("settings.description")}</p>
      {body}
      {stepUpDialog}
    </section>
  );
}
