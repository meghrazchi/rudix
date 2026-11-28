"use client";

import { useTranslations } from "next-intl";

import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  LABEL_CLASS,
} from "@/components/admin/bots/styles";
import type { EmailStatus } from "@/lib/api/admin-email";

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className={LABEL_CLASS}>{label}</dt>
      <dd className="mt-1 text-sm font-semibold break-all text-[#2a2640]">
        {value}
      </dd>
    </div>
  );
}

export function StatusCard({ status }: { status: EmailStatus }) {
  const t = useTranslations("adminEmail.status");
  const yesNo = (value: boolean) => (value ? t("yes") : t("no"));

  return (
    <section className={CARD_CLASS} aria-labelledby="email-status-title">
      <h2 id="email-status-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      {!status.enabled ? (
        <p
          role="note"
          className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          {t("disabledNotice")}
        </p>
      ) : null}
      {!status.provider_configured ? (
        <p
          role="note"
          className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
        >
          {t("notConfiguredNotice")}
        </p>
      ) : null}
      <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Field label={t("enabled")} value={yesNo(status.enabled)} />
        <Field label={t("provider")} value={status.provider} />
        <Field
          label={t("providerConfigured")}
          value={yesNo(status.provider_configured)}
        />
        <Field label={t("fromAddress")} value={status.from_address} />
        <Field label={t("fromName")} value={status.from_name} />
        <Field label={t("replyToSet")} value={yesNo(status.reply_to_set)} />
      </dl>
      <h3 className="mt-5 mb-2 text-sm font-semibold text-[#2a2640]">
        {t("last24h")}
      </h3>
      <dl className="grid grid-cols-3 gap-4">
        <Field label={t("sent")} value={String(status.deliveries_24h.sent)} />
        <Field
          label={t("failed")}
          value={String(status.deliveries_24h.failed)}
        />
        <Field
          label={t("queued")}
          value={String(status.deliveries_24h.queued)}
        />
      </dl>
    </section>
  );
}
