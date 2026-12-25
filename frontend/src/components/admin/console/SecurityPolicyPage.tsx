import { SectionPage } from "@/components/admin/console/SectionPage";
import { SecuritySettingsTab } from "@/components/settings/SecuritySettingsTab";

/** Sign-in rules, two-step sign-in, sessions and limits. */
export function SecurityPolicyPage() {
  return (
    <SectionPage>
      <SecuritySettingsTab />
    </SectionPage>
  );
}
