"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { RecoveryCodesPanel } from "@/components/auth/RecoveryCodesPanel";
import {
  SecondFactorInput,
  isSecondFactorComplete,
  toSecondFactor,
  type SecondFactorMode,
} from "@/components/auth/SecondFactorInput";
import { TotpEnrolmentPanel } from "@/components/auth/TotpEnrolmentPanel";
import { isApiClientError } from "@/lib/api/errors";
import {
  confirmLoginEnrolment,
  startLoginEnrolment,
  verifyMfaChallenge,
  type MfaEnrollResponse,
} from "@/lib/api/mfa";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  sessionFromMfaResponse,
  type MfaLoginChallenge,
} from "@/lib/auth-login";

type ErrorKey = "invalidCode" | "expired" | "locked" | "failed";

function errorKey(error: unknown): ErrorKey {
  if (!isApiClientError(error)) return "failed";
  if (error.code === "invalid_mfa_code") return "invalidCode";
  if (error.code === "invalid_or_expired_token") return "expired";
  if (error.status === 423 || error.code === "account_locked") return "locked";
  return "failed";
}

/**
 * Second step of sign-in (0.9.0, R09-02): a TOTP or recovery code for users
 * with a factor, or the enrolment the organisation requires (QR, setup key,
 * code, then the recovery codes) before the first session.
 */
export function MfaLoginStep({
  challenge,
  onSession,
  onRestart,
}: {
  challenge: MfaLoginChallenge;
  onSession: (session: AuthenticatedSession) => void;
  onRestart: () => void;
}) {
  const t = useTranslations("authMfa");
  const [mode, setMode] = useState<SecondFactorMode>("totp");
  const [value, setValue] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ErrorKey | null>(null);
  const [enrolment, setEnrolment] = useState<MfaEnrollResponse | null>(null);
  const [finished, setFinished] = useState<{
    session: AuthenticatedSession;
    codes: string[];
  } | null>(null);

  async function run(action: () => Promise<void>): Promise<void> {
    setPending(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(errorKey(caught));
      setValue("");
    } finally {
      setPending(false);
    }
  }

  const errorText = error ? t(`challenge.${error}`) : null;
  const restart = (
    <button
      type="button"
      onClick={onRestart}
      className="text-site-ink-muted mt-4 cursor-pointer text-sm font-semibold underline"
    >
      {t("challenge.back")}
    </button>
  );

  if (finished) {
    return (
      <RecoveryCodesPanel
        codes={finished.codes}
        onContinue={() => onSession(finished.session)}
      />
    );
  }

  if (challenge.enrolmentRequired) {
    return (
      <section aria-labelledby="mfa-enrol-title">
        <h2 id="mfa-enrol-title" className="mb-2 text-xl font-semibold">
          {t("enrolment.requiredTitle")}
        </h2>
        <p className="text-site-ink-muted mb-4 text-sm">
          {t("enrolment.requiredDescription")}
        </p>
        {enrolment ? (
          <TotpEnrolmentPanel
            enrolment={enrolment}
            pending={pending}
            error={errorText}
            onConfirm={(code) =>
              void run(async () => {
                const body = await confirmLoginEnrolment(
                  challenge.challengeToken,
                  code,
                );
                setFinished({
                  session: sessionFromMfaResponse(body, challenge.email),
                  codes: body.recovery_codes,
                });
              })
            }
          />
        ) : (
          <>
            {errorText ? (
              <p role="alert" className="mb-3 text-sm text-rose-700">
                {errorText}
              </p>
            ) : null}
            <button
              type="button"
              disabled={pending}
              onClick={() =>
                void run(async () => {
                  setEnrolment(
                    await startLoginEnrolment(challenge.challengeToken),
                  );
                })
              }
              className="bg-site-accent text-site-on-accent h-10 w-full rounded-full px-5 text-sm font-semibold disabled:opacity-60"
            >
              {pending ? t("enrolment.starting") : t("enrolment.start")}
            </button>
          </>
        )}
        {restart}
      </section>
    );
  }

  return (
    <section aria-labelledby="mfa-challenge-title">
      <h2 id="mfa-challenge-title" className="mb-2 text-xl font-semibold">
        {t("challenge.title")}
      </h2>
      <p className="text-site-ink-muted mb-4 text-sm">
        {mode === "recovery_code"
          ? t("challenge.recoveryDescription")
          : t("challenge.description")}
      </p>
      <form
        className="space-y-4"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (!isSecondFactorComplete(mode, value)) {
            setError("invalidCode");
            return;
          }
          void run(async () => {
            const body = await verifyMfaChallenge(
              challenge.challengeToken,
              toSecondFactor(mode, value),
            );
            onSession(sessionFromMfaResponse(body, challenge.email));
          });
        }}
      >
        <SecondFactorInput
          id="mfa-code"
          mode={mode}
          value={value}
          onChange={setValue}
          onModeChange={setMode}
          allowRecovery={challenge.methods.includes("recovery_code")}
        />
        {errorText ? (
          <p role="alert" className="text-sm text-rose-700">
            {errorText}
          </p>
        ) : null}
        <button
          type="submit"
          disabled={pending}
          className="bg-site-accent text-site-on-accent h-10 w-full rounded-full px-5 text-sm font-semibold disabled:opacity-60"
        >
          {pending ? t("challenge.verifying") : t("challenge.submit")}
        </button>
      </form>
      {restart}
    </section>
  );
}
