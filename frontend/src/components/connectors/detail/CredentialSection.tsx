"use client";

import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import type { ConnectorDiagnostics } from "@/lib/api/connectors";

/** State of the stored access and what it allows. */
export function CredentialSection({
  diagnostics,
}: {
  diagnostics: ConnectorDiagnostics | null | undefined;
}) {
  const t = useTranslations("connectors.detail");
  const status = diagnostics?.credential_status ?? "unknown";
  const scopes = diagnostics?.scopes ?? [];
  return (
    <section aria-labelledby="credentials-title" className="text-sm">
      <h2
        id="credentials-title"
        className="text-app-ink mb-3 text-base font-semibold"
      >
        {t("credentials.title")}
      </h2>
      <dl className="space-y-3">
        <div>
          <dt className="text-app-ink-subtle">{t("credentials.status")}</dt>
          <dd className="mt-0.5">
            <StatusText
              label={
                t.has(`statuses.${status}`) ? t(`statuses.${status}`) : status
              }
              tone={
                ["active", "unknown"].includes(status) ? "neutral" : "warning"
              }
            />
          </dd>
        </div>
        {diagnostics?.expires_at ? (
          <div>
            <dt className="text-app-ink-subtle">
              {t("credentials.expiresLabel")}
            </dt>
            <dd className="text-app-ink mt-0.5">
              <RelativeDate value={diagnostics.expires_at} />
            </dd>
          </div>
        ) : null}
        <div>
          <dt className="text-app-ink-subtle">{t("credentials.scopes")}</dt>
          <dd className="text-app-ink mt-0.5">
            {scopes.length === 0 ? (
              t("credentials.noScopes")
            ) : (
              <ul className="space-y-1 font-mono text-xs">
                {scopes.map((scope) => (
                  <li key={scope} className="break-all">
                    <bdi>{scope}</bdi>
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
}
