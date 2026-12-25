"use client";

import { Input } from "@/components/ui/Input";
import type { ProviderSecurityPolicy } from "@/lib/api/admin-governance";
import { useTranslations } from "next-intl";

type Props = {
  policy: ProviderSecurityPolicy;
  cloudFallbackAck: boolean;
  onPolicyChange: (next: ProviderSecurityPolicy) => void;
  onCloudFallbackAckChange: (checked: boolean) => void;
};

function requiresCloudFallbackAck(
  current: ProviderSecurityPolicy,
  next: Partial<ProviderSecurityPolicy>,
): boolean {
  const wasLocalOnly = current.local_only_mode;
  const turningOffLocalOnly = wasLocalOnly && next.local_only_mode === false;
  const enablingCloudFallback =
    !current.cloud_fallback_allowed && next.cloud_fallback_allowed === true;
  return turningOffLocalOnly || enablingCloudFallback;
}

export function ProviderSecuritySection({
  policy,
  cloudFallbackAck,
  onPolicyChange,
  onCloudFallbackAckChange,
}: Props) {
  const t = useTranslations("adminGovernance.providerSecurity");
  function update(patch: Partial<ProviderSecurityPolicy>) {
    const next = { ...policy, ...patch };
    if (!requiresCloudFallbackAck(policy, patch)) {
      onCloudFallbackAckChange(false);
    }
    onPolicyChange(next);
  }

  const needsCloudAck =
    policy.local_only_mode === false || policy.cloud_fallback_allowed === true;

  return (
    <article className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">{t("title")}</h2>
      <p className="text-app-ink-muted mt-1 text-[13px]">{t("description")}</p>

      <div className="mt-4 space-y-3">
        {/* Local-only mode */}
        <label className="border-app-border flex items-start justify-between gap-4 rounded-lg border p-3">
          <span className="flex-1 text-sm">
            <span className="text-app-ink block font-medium">
              {t("localOnly")}
            </span>
            <span className="text-app-ink-muted block text-[13px]">
              {t("localOnlyDescription")}
            </span>
          </span>
          <input
            type="checkbox"
            className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
            checked={policy.local_only_mode}
            onChange={(e) => update({ local_only_mode: e.target.checked })}
          />
        </label>

        {/* Cloud fallback allowed */}
        <label className="border-app-border flex items-start justify-between gap-4 rounded-lg border p-3">
          <span className="flex-1 text-sm">
            <span className="text-app-ink block font-medium">
              {t("cloudFallback")}
            </span>
            <span className="text-app-ink-muted block text-[13px]">
              {t("cloudFallbackDescription")}
            </span>
          </span>
          <input
            type="checkbox"
            className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
            checked={policy.cloud_fallback_allowed}
            onChange={(e) =>
              update({ cloud_fallback_allowed: e.target.checked })
            }
          />
        </label>

        {/* Admin-only model selection */}
        <label className="border-app-border flex items-start justify-between gap-4 rounded-lg border p-3">
          <span className="flex-1 text-sm">
            <span className="text-app-ink block font-medium">
              {t("adminOnly")}
            </span>
            <span className="text-app-ink-muted block text-[13px]">
              {t("adminOnlyDescription")}
            </span>
          </span>
          <input
            type="checkbox"
            className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
            checked={policy.admin_only_model_selection}
            onChange={(e) =>
              update({ admin_only_model_selection: e.target.checked })
            }
          />
        </label>

        {/* Allowed provider profiles */}
        <div className="border-app-border rounded-lg border p-3">
          <label className="text-app-ink mb-1 block text-sm font-medium">
            {t("allowedProfiles")}
          </label>
          <p className="text-app-ink-muted mb-2 text-[13px]">
            {t("allowedProfilesDescription")}{" "}
            <code className="bg-app-subtle rounded px-1">local, openai</code>).
          </p>
          <Input
            type="text"
            placeholder={t("profilesPlaceholder")}
            value={policy.allowed_provider_profiles.join(", ")}
            onChange={(e) => {
              const profiles = e.target.value
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean);
              update({ allowed_provider_profiles: profiles });
            }}
          />
        </div>

        {/* Retention warning acknowledgment */}
        {policy.local_only_mode ? (
          <label className="border-app-border bg-app-subtle text-app-ink flex items-start gap-2 rounded-lg border p-3 text-sm">
            <input
              type="checkbox"
              className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
              checked={policy.retention_warning_acknowledged}
              onChange={(e) =>
                update({ retention_warning_acknowledged: e.target.checked })
              }
            />
            <span>{t("retentionAcknowledgement")}</span>
          </label>
        ) : null}

        {/* Cloud fallback warning acknowledgment */}
        {needsCloudAck &&
        (policy.local_only_mode === false || policy.cloud_fallback_allowed) ? (
          <label className="border-app-warning bg-app-warning-soft text-app-warning flex items-start gap-2 rounded-lg border p-3 text-sm">
            <input
              type="checkbox"
              className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
              checked={cloudFallbackAck}
              onChange={(e) => onCloudFallbackAckChange(e.target.checked)}
            />
            <span>{t("cloudAcknowledgement")}</span>
          </label>
        ) : null}
      </div>
    </article>
  );
}
