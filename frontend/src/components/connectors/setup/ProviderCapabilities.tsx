"use client";

import { Fragment } from "react";
import { useTranslations } from "next-intl";

import type { ProviderSummary } from "@/lib/api/connector-providers";

/** What the connector brings along, as one line; details on hover. */
export function ProviderCapabilities({
  provider,
}: {
  provider: ProviderSummary;
}) {
  const t = useTranslations("connectors.setup");
  const known = provider.capabilities.capabilities.filter((capability) =>
    t.has(`capabilities.${capability}.label`),
  );
  if (known.length === 0) return null;
  return (
    <div>
      <dt className="text-app-ink-subtle">{t("capabilitiesTitle")}</dt>
      <dd className="text-app-ink mt-0.5">
        {known.map((capability, index) => (
          <Fragment key={capability}>
            {index > 0 ? " · " : null}
            <span title={t(`capabilities.${capability}.description`)}>
              {t(`capabilities.${capability}.label`)}
            </span>
          </Fragment>
        ))}
      </dd>
    </div>
  );
}
