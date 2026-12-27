"use client";

import { useTranslations } from "next-intl";

import { GOOGLE_DRIVE_SCOPES } from "@/components/connectors/setup/oauthScopes";
import {
  CallbackUrl,
  CodeLines,
  credentialLines,
  GuideStep,
  ScopeList,
  SetupGuide,
} from "@/components/connectors/setup/SetupGuide";

export function GoogleDriveSetupGuide({
  defaultOpen,
}: {
  defaultOpen?: boolean;
}) {
  const t = useTranslations("connectors.setup.googleDriveGuide");
  return (
    <SetupGuide guide="googleDriveGuide" defaultOpen={defaultOpen}>
      <GuideStep
        title={t("step1Title")}
        link={{
          open: t("open"),
          href: "https://console.cloud.google.com/",
          label: "console.cloud.google.com",
        }}
        instruction={t("step1Instruction")}
      />
      <GuideStep title={t("step2Title")} instruction={t("step2Instruction")} />
      <GuideStep title={t("step3Title")} instruction={t("step3Instruction")} />
      <GuideStep title={t("step4Title")} instruction={t("step4Instruction")}>
        <CallbackUrl copyLabel={t("copyCallback")} />
      </GuideStep>
      <GuideStep title={t("step5Title")} instruction={t("step5Instruction")}>
        <ScopeList guide="googleDriveGuide" scopes={GOOGLE_DRIVE_SCOPES} />
      </GuideStep>
      <GuideStep title={t("step6Title")} instruction={t("step6Instruction")}>
        <CodeLines lines={credentialLines("google_drive")} />
      </GuideStep>
    </SetupGuide>
  );
}
