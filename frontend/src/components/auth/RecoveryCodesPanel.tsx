"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { recoveryCodesFile } from "@/lib/api/mfa";

/** Recovery codes, shown once, with copy and .txt download. */
export function RecoveryCodesPanel({
  codes,
  onContinue,
}: {
  codes: string[];
  onContinue: () => void;
}) {
  const t = useTranslations("authMfa.recoveryCodes");
  const [copied, setCopied] = useState(false);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  function download(): void {
    const url = URL.createObjectURL(recoveryCodesFile(codes));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "rudix-recovery-codes.txt";
    anchor.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="space-y-4" data-testid="mfa-recovery-codes">
      <h2 className="text-lg font-semibold">{t("title")}</h2>
      <p className="text-sm opacity-80">{t("description")}</p>
      <ul className="grid grid-cols-2 gap-2 rounded-lg border border-[#c7c4d8] p-3 font-mono text-sm">
        {codes.map((code) => (
          <li key={code} data-testid="mfa-recovery-code">
            {code}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => void copy()}
          className="rounded-lg border border-[#c7c4d8] px-3 py-2 text-xs font-semibold"
        >
          {copied ? "✓ " : ""}
          {t("copy")}
        </button>
        <button
          type="button"
          onClick={download}
          className="rounded-lg border border-[#c7c4d8] px-3 py-2 text-xs font-semibold"
        >
          {t("download")}
        </button>
      </div>
      <button
        type="button"
        onClick={onContinue}
        className="h-10 w-full rounded-full bg-[#3525cd] px-5 text-sm font-semibold text-white"
      >
        {t("continue")}
      </button>
    </div>
  );
}
