"use client";

import { AdminWorkspacePortabilityPage } from "@/components/admin/AdminWorkspacePortabilityPage";
import { SectionPage } from "@/components/admin/console/SectionPage";
import { useOrganizationSection } from "@/components/admin/console/use-organization-section";
import { DangerZoneSection } from "@/components/settings/organization/DangerZoneSection";

/** Export and import; owners can also transfer or close the organization. */
export function DataPage() {
  const { capabilities, isOwner, session } = useOrganizationSection();
  return (
    <>
      <AdminWorkspacePortabilityPage />
      {isOwner ? (
        <SectionPage>
          <DangerZoneSection capabilities={capabilities} session={session} />
        </SectionPage>
      ) : null}
    </>
  );
}
