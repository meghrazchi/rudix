"use client";

import { useTranslations } from "next-intl";

import { AllAutomations } from "@/components/admin/automations/AllAutomations";
import { AutomationSettings } from "@/components/admin/automations/AutomationSettings";
import { useAutomationSettings } from "@/components/admin/automations/use-admin-automations";
import { AdminPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import { useFeatureFlags } from "@/lib/use-feature-flags";

function Content() {
  const settings = useAutomationSettings();
  return (
    <>
      <AutomationSettings state={settings} />
      <AllAutomations />
    </>
  );
}

/** Switches, budget and every automation of the organization. */
export function AdminAutomationsPage() {
  const t = useTranslations("adminAutomations");
  const { flags, isLoading } = useFeatureFlags();
  return (
    <AdminPage page="automationSettings">
      {flags.automations === true ? (
        <Content />
      ) : isLoading ? (
        <SkeletonBlock rows={5} />
      ) : (
        // The server answers nothing here while the feature is off.
        <Notice
          tone="warning"
          action={
            <Button size="sm" href="/admin/organization/features">
              {t("features")}
            </Button>
          }
        >
          {t("off")}
        </Notice>
      )}
    </AdminPage>
  );
}
