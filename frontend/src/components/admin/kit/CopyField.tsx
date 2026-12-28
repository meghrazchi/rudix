"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";

/** A value to paste elsewhere: address, DNS record or a new secret. */
export function CopyField({ label, value }: { label: string; value: string }) {
  const t = useTranslations("adminKit");
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
  }
  const Icon = state === "copied" ? Check : Copy;
  return (
    <div>
      <p className="text-app-ink mb-1.5 text-sm font-medium">{label}</p>
      <div className="flex items-start gap-2">
        <code
          dir="ltr"
          className="border-app-border text-app-ink min-w-0 flex-1 rounded-lg border px-3 py-2 text-start text-[13px] leading-5 break-all"
        >
          {value}
        </code>
        <Button
          aria-label={t("copyNamed", { name: label })}
          icon={<Icon aria-hidden="true" className="h-4 w-4" />}
          onClick={() => void copy()}
        >
          {state === "copied" ? t("copied") : t("copy")}
        </Button>
      </div>
      <p role="status" className="text-app-danger mt-1 text-sm empty:hidden">
        {state === "failed" ? t("copyFailed") : null}
      </p>
    </div>
  );
}
