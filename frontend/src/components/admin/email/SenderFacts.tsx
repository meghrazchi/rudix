"use client";

import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import type { EmailStatus } from "@/lib/api/admin-email";

/** Who the messages come from and which service sends them. */
export function SenderFacts({ status }: { status: EmailStatus }) {
  const t = useTranslations("adminEmail.status");
  const yesNo = (value: boolean) => (value ? t("yes") : t("no"));
  return (
    <div className="space-y-3">
      <FactList
        facts={[
          { label: t("fromName"), value: status.from_name || null },
          { label: t("fromAddress"), value: status.from_address || null },
          { label: t("replyToSet"), value: yesNo(status.reply_to_set) },
          { label: t("enabled"), value: yesNo(status.enabled) },
          { label: t("provider"), value: status.provider },
          {
            label: t("providerConfigured"),
            value: yesNo(status.provider_configured),
          },
        ]}
      />
      <p className="text-app-ink-muted text-sm">{t("operator")}</p>
    </div>
  );
}
