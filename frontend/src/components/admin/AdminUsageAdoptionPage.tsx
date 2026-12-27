"use client";

import { UserPlus } from "lucide-react";
import { useTranslations } from "next-intl";

import { AdoptionOverview } from "@/components/admin/adoption/AdoptionOverview";
import { AdoptionPeople } from "@/components/admin/adoption/AdoptionPeople";
import { AdoptionSteps } from "@/components/admin/adoption/AdoptionSteps";
import {
  DateWindowSelect,
  useDateWindow,
} from "@/components/admin/insights/DateWindowSelect";
import { ExportMenu } from "@/components/admin/insights/ExportMenu";
import { useRoleLabel } from "@/components/admin/insights/use-role-label";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs } from "@/components/ui/Tabs";
import { useUrlFilter } from "@/components/ui/use-url-state";
import { exportUsageAdoption } from "@/lib/api/usage-adoption";
import type { AppRole } from "@/lib/auth-session";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const ROLES: readonly AppRole[] = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "security_admin",
  "billing_admin",
  "developer",
];

/** Who uses Rudix and where people get stuck, for owners and admins. */
export function AdminUsageAdoptionPage() {
  const t = useTranslations("adminUsageAdoption");
  const { state } = useAuthSession();
  if (!canViewAdminUsage(state.session?.role)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("access.restrictedTitle")}
          description={t("access.restrictedDescription")}
        />
      </PageContainer>
    );
  }
  return <AdoptionReport />;
}

function AdoptionReport() {
  const t = useTranslations("adminUsageAdoption");
  const nav = useTranslations("nav.items.adoption");
  const roleLabel = useRoleLabel();
  const dates = useDateWindow();
  const [role, setRole] = useUrlFilter<string>("role", ROLES);
  const { window, previous } = dates;

  const roleSelect = (
    <div className="w-48">
      <Select
        aria-label={t("filters.role")}
        value={role ?? ""}
        onChange={(event) => setRole(event.target.value || null)}
      >
        <option value="">{t("filters.all")}</option>
        {ROLES.map((option) => (
          <option key={option} value={option}>
            {roleLabel(option)}
          </option>
        ))}
      </Select>
    </div>
  );
  const filters = (
    <div className="flex flex-wrap items-center gap-2">
      <DateWindowSelect state={dates} />
      {roleSelect}
    </div>
  );

  return (
    <PageContainer>
      <PageHeader
        title={nav("label")}
        description={t("header.description")}
        actions={
          <>
            <ExportMenu
              formats={["csv"]}
              fileName="usage-adoption"
              load={() =>
                exportUsageAdoption({ ...window, ...(role ? { role } : {}) })
              }
            />
            <Button
              href="/admin/people/members"
              icon={<UserPlus aria-hidden="true" className="h-4 w-4" />}
            >
              {t("actions.inviteUser")}
            </Button>
          </>
        }
      />
      <Tabs
        label={nav("label")}
        tabs={[
          {
            id: "overview",
            label: t("tabs.overview"),
            content: (
              <div className="space-y-6">
                {filters}
                <AdoptionOverview
                  window={window}
                  previous={previous}
                  role={role}
                />
              </div>
            ),
          },
          {
            id: "steps",
            label: t("tabs.steps"),
            content: (
              <div className="space-y-6">
                {roleSelect}
                <AdoptionSteps role={role} />
              </div>
            ),
          },
          {
            id: "people",
            label: t("tabs.people"),
            content: (
              <div className="space-y-6">
                {filters}
                <AdoptionPeople window={window} role={role} />
              </div>
            ),
          },
        ]}
      />
    </PageContainer>
  );
}
