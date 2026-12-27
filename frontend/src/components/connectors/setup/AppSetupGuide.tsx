"use client";

import { useTranslations } from "next-intl";

import {
  CallbackUrl,
  CodeLines,
  credentialLines,
  GuideStep,
  SetupGuide,
} from "@/components/connectors/setup/SetupGuide";
import type { ProviderSummary } from "@/lib/api/connector-providers";

/** The four steps every source needs once; new sources need no own guide. */
export function AppSetupGuide({
  provider,
  defaultOpen,
}: {
  provider: ProviderSummary;
  defaultOpen?: boolean;
}) {
  const t = useTranslations("connectors.setup.appGuide");
  const { app_console_url: consoleUrl, app_scopes: scopes = [] } = provider;
  return (
    <SetupGuide
      guide="appGuide"
      provider={provider.display_name}
      defaultOpen={defaultOpen}
    >
      <GuideStep
        title={t("step1Title")}
        link={
          consoleUrl
            ? {
                open: t("open"),
                href: consoleUrl,
                label: new URL(consoleUrl).hostname,
              }
            : undefined
        }
        instruction={t("step1Instruction")}
      />
      <GuideStep title={t("step2Title")} instruction={t("step2Instruction")}>
        <CallbackUrl copyLabel={t("copyCallback")} />
      </GuideStep>
      {scopes.length > 0 ? (
        <GuideStep title={t("step3Title")} instruction={t("step3Instruction")}>
          <CodeLines lines={scopes} />
        </GuideStep>
      ) : null}
      <GuideStep title={t("step4Title")} instruction={t("step4Instruction")}>
        <CodeLines lines={credentialLines(provider.key)} />
      </GuideStep>
    </SetupGuide>
  );
}
