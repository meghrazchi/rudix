"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";
import { SectionPage } from "@/components/admin/console/SectionPage";
import { useOrganizationSection } from "@/components/admin/console/use-organization-section";

const WorkspaceDefaultsSection = dynamic(
  () =>
    import("@/components/settings/organization/WorkspaceDefaultsSection").then(
      (module) => module.WorkspaceDefaultsSection,
    ),
  { loading: ConsoleLoading },
);
const AdminOnboardingPage = dynamic(
  () =>
    import("@/components/admin/AdminOnboardingPage").then(
      (module) => module.AdminOnboardingPage,
    ),
  { loading: ConsoleLoading },
);

/** Starting values for everyone, and onboarding. */
export function DefaultsPage() {
  const { capabilities, isAdmin } = useOrganizationSection();
  return (
    <ConsoleTabs
      page="workspaceDefaults"
      tabs={[
        {
          id: "defaults",
          content: (
            <SectionPage>
              <WorkspaceDefaultsSection
                capabilities={capabilities}
                isAdmin={isAdmin}
              />
            </SectionPage>
          ),
        },
        { id: "onboarding", content: <AdminOnboardingPage /> },
      ]}
    />
  );
}
