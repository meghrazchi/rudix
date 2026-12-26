"use client";

import { useTranslations } from "next-intl";

import {
  CONFLUENCE_SCOPES,
  GOOGLE_DRIVE_SCOPES,
  MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES,
  type OAuthScope,
} from "@/components/connectors/setup/oauthScopes";
import { detectScopeRisks } from "@/components/connectors/setup/scopeRisk";
import type { ConnectorSetupState } from "@/components/connectors/setup/types";
import type { WizardStepProps } from "@/components/connectors/wizard/types";
import { StatusText } from "@/components/documents/StatusText";
import { Checkbox } from "@/components/ui/Checkbox";
import type { ProviderSummary } from "@/lib/api/connector-providers";

const PROVIDER_SCOPES: Record<string, OAuthScope[]> = {
  confluence: CONFLUENCE_SCOPES,
  google_drive: GOOGLE_DRIVE_SCOPES,
  "microsoft-sharepoint-onedrive": MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES,
};

/** What the connector asks for, to be confirmed before it connects. */
export function PermissionReviewStep({
  state,
  onChange,
  provider,
}: WizardStepProps<ConnectorSetupState> & { provider: ProviderSummary }) {
  const t = useTranslations("connectors.setup.permissions");
  const scopes = (PROVIDER_SCOPES[provider.key] ?? []).map(
    ({ scope }) => scope,
  );
  const risks = detectScopeRisks(scopes, provider.key, state.config_values);
  const isBroad = risks.length > 0;

  return (
    <div className="space-y-5 text-sm">
      {isBroad ? (
        <div>
          <StatusText tone="warning" label={t("broadTitle")} />
          <p className="text-app-ink-muted mt-0.5">{t("broadDescription")}</p>
        </div>
      ) : null}
      <dl className="space-y-4">
        <div>
          <dt className="text-app-ink-subtle">{t("requestedScopes")}</dt>
          {scopes.length === 0 ? (
            <dd className="text-app-ink mt-0.5">{t("noOAuthScopes")}</dd>
          ) : (
            scopes.map((scope) => {
              const risk = risks.find((entry) => entry.scope === scope);
              return (
                <dd key={scope} className="text-app-ink mt-1.5">
                  <bdi className="font-mono text-xs break-all">{scope}</bdi>
                  {risk ? (
                    <span className="text-app-warning block">
                      {t(`risks.${risk.code}`, { scope })}
                    </span>
                  ) : null}
                </dd>
              );
            })
          )}
        </div>
        {(
          [
            ["syncDirection", "syncDescription"],
            ["retention", "retentionDescription"],
            ["access", "accessDescription"],
          ] as const
        ).map(([label, text]) => (
          <div key={label}>
            <dt className="text-app-ink-subtle">{t(label)}</dt>
            <dd className="text-app-ink mt-0.5">{t(text)}</dd>
          </div>
        ))}
      </dl>
      <Checkbox
        data-testid="permission-review-confirm"
        label={t("confirmTitle")}
        description={t(isBroad ? "confirmBroad" : "confirmNormal")}
        checked={state.confirmed}
        onChange={(event) => onChange({ confirmed: event.target.checked })}
      />
    </div>
  );
}
