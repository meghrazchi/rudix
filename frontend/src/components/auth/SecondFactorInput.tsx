"use client";

import { useTranslations } from "next-intl";

import type { SecondFactor } from "@/lib/api/mfa";

export type SecondFactorMode = "totp" | "recovery_code";

export function toSecondFactor(
  mode: SecondFactorMode,
  value: string,
): SecondFactor {
  return mode === "recovery_code" ? { recoveryCode: value } : { code: value };
}

export function isSecondFactorComplete(
  mode: SecondFactorMode,
  value: string,
): boolean {
  const compact = value.replace(/[\s-]/g, "");
  return mode === "recovery_code"
    ? compact.length === 10
    : /^\d{6}$/.test(compact);
}

/** Code field with the one-time-code hints and a recovery-code toggle. */
export function SecondFactorInput({
  id,
  mode,
  value,
  onChange,
  onModeChange,
  allowRecovery = true,
  namespace = "challenge",
}: {
  id: string;
  mode: SecondFactorMode;
  value: string;
  onChange: (value: string) => void;
  onModeChange: (mode: SecondFactorMode) => void;
  allowRecovery?: boolean;
  namespace?: "challenge" | "stepUp";
}) {
  const t = useTranslations(`authMfa.${namespace}`);
  const isRecovery = mode === "recovery_code";
  return (
    <div className="space-y-2">
      <label className="block" htmlFor={id}>
        <span className="mb-1 block text-xs font-medium opacity-80">
          {isRecovery ? t("recoveryLabel") : t("codeLabel")}
        </span>
        <input
          id={id}
          data-overlay-autofocus="true"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          inputMode={isRecovery ? "text" : "numeric"}
          autoComplete={isRecovery ? "off" : "one-time-code"}
          autoCapitalize="none"
          spellCheck={false}
          maxLength={isRecovery ? 16 : 8}
          placeholder={isRecovery ? "xxxxx-xxxxx" : "123456"}
          className="h-10 w-full rounded-lg border border-[#c7c4d8] px-3 font-mono text-sm tracking-widest outline-none focus:ring focus:ring-[#3525cd]/20"
        />
      </label>
      {allowRecovery ? (
        <button
          type="button"
          onClick={() => {
            onChange("");
            onModeChange(isRecovery ? "totp" : "recovery_code");
          }}
          className="cursor-pointer text-xs font-semibold underline"
        >
          {isRecovery ? t("useCode") : t("useRecovery")}
        </button>
      ) : null}
    </div>
  );
}
