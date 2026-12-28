"use client";

import { useTranslations } from "next-intl";

import type { PolicyForm } from "@/components/protect/PolicyDialog";
import type { DetectorKey } from "@/lib/schemas/ai-security";

/** What the policy will do, in a few sentences. */
export function PolicyPreview({
  detector,
  values,
}: {
  detector: DetectorKey;
  values: PolicyForm;
}) {
  const t = useTranslations("protect");
  const numbers = Object.fromEntries(
    Object.entries(values.thresholds).map(([key, value]) => [
      key,
      String(value) || "?",
    ]),
  );
  return (
    <section
      aria-live="polite"
      className="border-app-border bg-app-subtle rounded-lg border p-4 text-sm"
    >
      <h3 className="mb-1 font-semibold">{t("preview.title")}</h3>
      {values.enabled ? (
        <p>
          {t(`preview.when.${detector}`, numbers)}{" "}
          {t(`preview.then.${values.action}`, {
            severity: t(`severity.${values.severity}`),
          })}{" "}
          {t(`preview.target.${values.applies_to}`)}
        </p>
      ) : (
        <p>{t("preview.off")}</p>
      )}
    </section>
  );
}
