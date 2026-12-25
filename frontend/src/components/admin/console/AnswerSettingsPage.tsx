"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";
import { SectionPage } from "@/components/admin/console/SectionPage";

const RagProfilesSection = dynamic(
  () =>
    import("@/components/settings/RagProfilesSection").then(
      (module) => module.RagProfilesSection,
    ),
  { loading: ConsoleLoading },
);
const AdminAIResponsePolicyPage = dynamic(
  () =>
    import("@/components/admin/AdminAIResponsePolicyPage").then(
      (module) => module.AdminAIResponsePolicyPage,
    ),
  { loading: ConsoleLoading },
);
const PromptTemplatesSection = dynamic(
  () =>
    import("@/components/settings/PromptTemplatesSection").then(
      (module) => module.PromptTemplatesSection,
    ),
  { loading: ConsoleLoading },
);

/** How answers are searched, written and limited. */
export function AnswerSettingsPage() {
  return (
    <ConsoleTabs
      page="answerSettings"
      tabs={[
        {
          id: "retrieval",
          content: (
            <SectionPage>
              <RagProfilesSection />
            </SectionPage>
          ),
        },
        { id: "policy", content: <AdminAIResponsePolicyPage /> },
        {
          id: "prompts",
          content: (
            <SectionPage>
              <PromptTemplatesSection />
            </SectionPage>
          ),
        },
      ]}
    />
  );
}
