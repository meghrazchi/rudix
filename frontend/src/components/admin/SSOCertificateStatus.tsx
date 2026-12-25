"use client";

import { useTranslations } from "next-intl";

import type { SSOConfig } from "@/lib/api/sso";

/** 0.9.0 (R09-10): whether the IdP signing certificate can verify sign-ins. */
export function CertificateStatus({ config }: { config: SSOConfig }) {
  const t = useTranslations("adminSso");
  const status = config.certificate_status ?? "missing";
  const count = config.certificate_count ?? 0;
  const blocking =
    status !== "configured" && config.signature_required !== false;
  return (
    <div
      data-testid="sso-certificate-status"
      className={`rounded-lg border px-3 py-2 text-sm ${
        status === "configured"
          ? "border-app-success bg-app-success-soft text-app-success"
          : "border-app-warning bg-app-warning-soft text-app-warning"
      }`}
    >
      <p>
        <span className="font-semibold">{t("certificate.label")}:</span>{" "}
        {status === "configured"
          ? t("certificate.configured", { count })
          : status === "invalid"
            ? t("certificate.invalid")
            : t("certificate.missing")}
      </p>
      {blocking ? (
        <p className="mt-1 text-[13px]">{t("certificate.missingGuidance")}</p>
      ) : null}
      <p className="mt-1 text-[13px] opacity-80">
        {t("certificate.errorGuidance")}
      </p>
    </div>
  );
}
