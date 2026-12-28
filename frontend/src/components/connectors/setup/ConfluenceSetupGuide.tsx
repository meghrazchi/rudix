"use client";

import { useTranslations } from "next-intl";

import { CONFLUENCE_SCOPES } from "@/components/connectors/setup/oauthScopes";
import {
  CallbackUrl,
  CodeLines,
  credentialLines,
  GuideStep,
  ScopeList,
  SetupGuide,
} from "@/components/connectors/setup/SetupGuide";

export function ConfluenceSetupGuide({
  defaultOpen,
}: {
  defaultOpen?: boolean;
}) {
  const t = useTranslations("connectors.setup.confluenceGuide");
  return (
    <SetupGuide guide="confluenceGuide" defaultOpen={defaultOpen}>
      <GuideStep
        title={t("step1Title")}
        link={{
          open: t("open"),
          href: "https://developer.atlassian.com/console/myapps/",
          label: "developer.atlassian.com/console/myapps",
        }}
        instruction={t("step1Instruction")}
      />
      <GuideStep title={t("step2Title")} instruction={t("step2Instruction")} />
      <GuideStep title={t("step3Title")} instruction={t("step3Instruction")}>
        <CallbackUrl copyLabel={t("copyCallback")} />
      </GuideStep>
      <GuideStep title={t("step4Title")} instruction={t("step4Instruction")}>
        <ScopeList guide="confluenceGuide" scopes={CONFLUENCE_SCOPES} />
      </GuideStep>
      <GuideStep title={t("step5Title")} instruction={t("step5Instruction")}>
        <CodeLines lines={credentialLines("confluence")} />
        <p className="text-app-ink-muted mt-2">{t("credentialsNote")}</p>
      </GuideStep>
    </SetupGuide>
  );
}
