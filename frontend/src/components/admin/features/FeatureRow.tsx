"use client";

import { useLocale, useTranslations } from "next-intl";

import { OPERATOR_ONLY } from "@/components/admin/features/feature-groups";
import { Button } from "@/components/ui/Button";
import { Switch } from "@/components/ui/Switch";
import type { SupportedLocale } from "@/i18n/routing";
import type { FeatureFlagDetail } from "@/lib/api/feature-flags";
import { formatDateTime, formatRelativeTime } from "@/lib/i18n-format";

/** One feature: what it does, on or off, and whether it was changed here. */
export function FeatureRow({
  flag,
  label,
  about,
  busy,
  onToggle,
  onReset,
}: {
  flag: FeatureFlagDetail;
  label: string;
  about: string | undefined;
  busy: boolean;
  onToggle: () => void;
  onReset: () => void;
}) {
  const t = useTranslations("adminFeatureFlags");
  const locale = useLocale() as SupportedLocale;
  if (OPERATOR_ONLY.has(flag.name)) {
    return (
      <li className="py-4">
        <p className="text-app-ink text-sm">{label}</p>
        <p className="text-app-ink-subtle mt-0.5 text-sm">{about}</p>
        <p className="text-app-ink-muted mt-1 text-sm">
          {t("byOperator", { state: t(flag.enabled ? "on" : "off") })}
        </p>
      </li>
    );
  }
  return (
    <li className="py-4">
      <Switch
        label={label}
        description={about}
        checked={flag.enabled}
        disabled={busy}
        onCheckedChange={onToggle}
      />
      {flag.has_org_override ? (
        <div className="text-app-ink-muted mt-1 flex flex-wrap items-center gap-x-3 text-sm">
          <span
            title={
              flag.overridden_at
                ? formatDateTime(flag.overridden_at, locale)
                : undefined
            }
          >
            {flag.overridden_at
              ? t("changed", {
                  when: formatRelativeTime(flag.overridden_at, locale),
                })
              : t("changedNoDate")}
            {flag.override_reason ? `: ${flag.override_reason}` : null}
          </span>
          <Button variant="ghost" size="sm" loading={busy} onClick={onReset}>
            {t(flag.env_default ? "resetOn" : "resetOff")}
          </Button>
        </div>
      ) : null}
    </li>
  );
}
