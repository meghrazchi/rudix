"use client";

import { useTranslations } from "next-intl";

import {
  CallbackUrl,
  CodeLines,
  credentialLines,
  GuideStep,
  SetupGuide,
} from "@/components/connectors/setup/SetupGuide";

export function NotionSetupGuide({ defaultOpen }: { defaultOpen?: boolean }) {
  const t = useTranslations("connectors.setup.notionGuide");
  return (
    <SetupGuide guide="notionGuide" defaultOpen={defaultOpen}>
      <GuideStep
        title={t("step1Title")}
        link={{
          open: t("open"),
          href: "https://www.notion.so/my-integrations",
          label: "notion.so/my-integrations",
        }}
        instruction={t("step1Instruction")}
      />
      <GuideStep title={t("step2Title")} instruction={t("step2Instruction")}>
        <CallbackUrl copyLabel={t("copyCallback")} />
      </GuideStep>
      <GuideStep title={t("step3Title")} instruction={t("step3Instruction")}>
        <CodeLines lines={credentialLines("notion")} />
      </GuideStep>
      <GuideStep title={t("step4Title")} instruction={t("step4Instruction")} />
    </SetupGuide>
  );
}
