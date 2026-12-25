"use client";

import { SectionPage } from "@/components/admin/console/SectionPage";
import { useOrganizationSection } from "@/components/admin/console/use-organization-section";
import { OrgProfileSection } from "@/components/settings/organization/OrgProfileSection";
import { publicEnv } from "@/lib/public-env";

/** Name, logo and plan of the organization. */
export function OrganizationPage() {
  const { capabilities, isAdmin, session } = useOrganizationSection();
  const billingHref =
    publicEnv(
      "NEXT_PUBLIC_SETTINGS_BILLING_URL",
      process.env.NEXT_PUBLIC_SETTINGS_BILLING_URL,
    )?.trim() || "/admin/organization/billing";
  return (
    <SectionPage>
      <OrgProfileSection
        capabilities={capabilities}
        isAdmin={isAdmin}
        session={session}
        billingHref={billingHref}
      />
    </SectionPage>
  );
}
