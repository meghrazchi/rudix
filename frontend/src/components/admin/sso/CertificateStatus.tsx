"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import type { SSOConfig } from "@/lib/api/sso";

/** 0.9.0 (R09-10): whether the IdP signing certificate can verify sign-ins. */
export function CertificateStatus({ config }: { config: SSOConfig }) {
  const t = useTranslations("adminSso");
  const status = config.certificate_status ?? "missing";
  const text = `${t("certificate.label")}: ${
    status === "configured"
      ? t("certificate.configured", { count: config.certificate_count ?? 0 })
      : t(`certificate.${status === "invalid" ? "invalid" : "missing"}`)
  }`;
  return (
    <div data-testid="sso-certificate-status">
      {status === "configured" ? (
        <p className="text-app-ink-muted text-sm">{text}</p>
      ) : (
        <Notice tone="warning">
          <p className="font-medium">{text}</p>
          {config.signature_required === false ? null : (
            <p className="text-app-ink-muted mt-1">
              {t("certificate.missingGuidance")}
            </p>
          )}
        </Notice>
      )}
    </div>
  );
}
