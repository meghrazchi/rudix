"use client";

import { Suspense, lazy, useState } from "react";
import { useTranslations } from "next-intl";

import type { MfaEnrollResponse } from "@/lib/api/mfa";

const TotpQrCode = lazy(() => import("@/components/auth/TotpQrCode"));

/** QR code, setup key with copy, and the confirmation code field. */
export function TotpEnrolmentPanel({
  enrolment,
  pending,
  error,
  onConfirm,
}: {
  enrolment: MfaEnrollResponse;
  pending: boolean;
  error: string | null;
  onConfirm: (code: string) => void;
}) {
  const t = useTranslations("authMfa.enrolment");
  const [code, setCode] = useState("");
  const [copied, setCopied] = useState(false);

  async function copySecret(): Promise<void> {
    try {
      await navigator.clipboard.writeText(enrolment.secret);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        onConfirm(code);
      }}
    >
      <p className="text-sm">{t("scanQr")}</p>
      <div className="flex justify-center">
        <Suspense
          fallback={<p className="text-xs opacity-70">{t("qrLoading")}</p>}
        >
          <TotpQrCode uri={enrolment.otpauth_uri} label={t("qrLabel")} />
        </Suspense>
      </div>
      <div>
        <p className="mb-1 text-xs font-medium opacity-80">
          {t("secretLabel")}
        </p>
        <div className="flex items-center gap-2">
          <code
            data-testid="mfa-secret"
            className="flex-1 rounded-lg border border-[#c7c4d8] px-3 py-2 font-mono text-xs break-all"
          >
            {enrolment.secret}
          </code>
          <button
            type="button"
            onClick={() => void copySecret()}
            className="rounded-lg border border-[#c7c4d8] px-3 py-2 text-xs font-semibold"
          >
            {copied ? t("copied") : t("copySecret")}
          </button>
        </div>
      </div>
      <label className="block" htmlFor="mfa-enrol-code">
        <span className="mb-1 block text-xs font-medium opacity-80">
          {t("codeLabel")}
        </span>
        <input
          id="mfa-enrol-code"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={8}
          className="h-10 w-full rounded-lg border border-[#c7c4d8] px-3 font-mono text-sm tracking-widest outline-none focus:ring focus:ring-[#3525cd]/20"
        />
      </label>
      {error ? (
        <p role="alert" className="text-sm text-rose-700">
          {error}
        </p>
      ) : null}
      <button
        type="submit"
        disabled={pending}
        className="h-10 w-full rounded-full bg-[#3525cd] px-5 text-sm font-semibold text-white disabled:opacity-60"
      >
        {pending ? t("confirming") : t("confirm")}
      </button>
    </form>
  );
}
