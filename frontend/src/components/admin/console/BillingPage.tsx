import { SectionPage } from "@/components/admin/console/SectionPage";
import { BillingSettingsTab } from "@/components/settings/BillingSettingsTab";

/** Plan, invoices and usage. */
export function BillingPage() {
  return (
    <SectionPage>
      <BillingSettingsTab />
    </SectionPage>
  );
}
