"use client";

import dynamic from "next/dynamic";

import { ConsoleLoading } from "@/components/admin/console/ConsoleLoading";
import { ConsoleTabs } from "@/components/admin/console/ConsoleTabs";
import { SectionPage } from "@/components/admin/console/SectionPage";
import { useOrganizationSection } from "@/components/admin/console/use-organization-section";

const IngestionDefaultsSection = dynamic(
  () =>
    import("@/components/settings/organization/IngestionDefaultsSection").then(
      (module) => module.IngestionDefaultsSection,
    ),
  { loading: ConsoleLoading },
);
const ChunkingProfilesSection = dynamic(
  () =>
    import("@/components/settings/ChunkingProfilesSection").then(
      (module) => module.ChunkingProfilesSection,
    ),
  { loading: ConsoleLoading },
);
const AdminFailedJobsPage = dynamic(
  () =>
    import("@/components/admin/AdminFailedJobsPage").then(
      (module) => module.AdminFailedJobsPage,
    ),
  { loading: ConsoleLoading },
);
const AdminDeletionStatusPage = dynamic(
  () =>
    import("@/components/admin/AdminDeletionStatusPage").then(
      (module) => module.AdminDeletionStatusPage,
    ),
  { loading: ConsoleLoading },
);

/** Rules, splitting, failed jobs and deletions. */
export function ProcessingPage() {
  const { capabilities, isAdmin } = useOrganizationSection();
  return (
    <ConsoleTabs
      page="processing"
      tabs={[
        {
          id: "rules",
          content: (
            <SectionPage>
              <IngestionDefaultsSection
                capabilities={capabilities}
                isAdmin={isAdmin}
              />
            </SectionPage>
          ),
        },
        {
          id: "chunking",
          content: (
            <SectionPage>
              <ChunkingProfilesSection />
            </SectionPage>
          ),
        },
        { id: "failed", content: <AdminFailedJobsPage /> },
        { id: "deletions", content: <AdminDeletionStatusPage /> },
      ]}
    />
  );
}
