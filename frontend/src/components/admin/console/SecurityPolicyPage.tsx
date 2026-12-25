import { AdminPage } from "@/components/admin/kit/AdminPage";
import { SecuritySettingsTab } from "@/components/settings/SecuritySettingsTab";

/** Sign-in rules, two-step sign-in, sessions and answer protection. */
export function SecurityPolicyPage() {
  return (
    <AdminPage page="securityPolicy" width="narrow">
      <SecuritySettingsTab />
    </AdminPage>
  );
}
