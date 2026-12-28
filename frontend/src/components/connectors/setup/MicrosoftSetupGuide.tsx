"use client";

import { useTranslations } from "next-intl";

import { MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES } from "@/components/connectors/setup/oauthScopes";
import {
  CallbackUrl,
  GuideStep,
  ScopeList,
  SetupGuide,
} from "@/components/connectors/setup/SetupGuide";

export function MicrosoftSharePointOneDriveSetupGuide({
  defaultOpen,
}: {
  defaultOpen?: boolean;
}) {
  const t = useTranslations("connectors.setup.microsoftGuide");
  return (
    <SetupGuide guide="microsoftGuide" defaultOpen={defaultOpen}>
      <GuideStep
        title={t("step1Title")}
        link={{
          open: t("open"),
          href: "https://portal.azure.com/",
          label: t("azurePortal"),
        }}
        instruction={t("step1Instruction")}
      />
      <GuideStep title={t("step2Title")} instruction={t("step2Instruction")}>
        <CallbackUrl copyLabel={t("copyCallback")} />
      </GuideStep>
      <GuideStep title={t("step3Title")} instruction={t("step3Instruction")}>
        <ScopeList
          guide="microsoftGuide"
          scopes={MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES}
        />
      </GuideStep>
      <GuideStep title={t("step4Title")} instruction={t("step4Instruction")} />
    </SetupGuide>
  );
}
