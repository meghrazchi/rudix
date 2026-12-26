"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ExportMenu } from "@/components/admin/insights/ExportMenu";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { StageCostSection } from "@/components/admin/usage/StageCostSection";
import { UsageByDate } from "@/components/admin/usage/UsageByDate";
import { UsageFilterBar } from "@/components/admin/usage/UsageFilterBar";
import { UsageOverview } from "@/components/admin/usage/UsageOverview";
import { UsagePeople } from "@/components/admin/usage/UsagePeople";
import {
  NO_FILTERS,
  useUsageData,
} from "@/components/admin/usage/use-usage-data";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs } from "@/components/ui/Tabs";
import { exportUsageDashboard } from "@/lib/api/admin-usage";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

/** Usage and estimated cost of the organization, for owners and admins. */
export function AdminUsagePage() {
  const t = useTranslations("adminUsage");
  const nav = useTranslations("nav.items.usage");
  const { state } = useAuthSession();
  const allowed = canViewAdminUsage(state.session?.role);
  const [period, setPeriod] = usePeriod();
  const [filters, setFilters] = useState(NO_FILTERS);
  const data = useUsageData(period, filters, allowed);
  const { error } = data.usage;

  if (!allowed || isForbiddenError(error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedDesc")}
          requestId={extractRequestIdFromError(error)}
        />
      </PageContainer>
    );
  }

  const filterBar = <UsageFilterBar filters={filters} onChange={setFilters} />;
  return (
    <PageContainer>
      <PageHeader
        title={nav("label")}
        description={t("intro")}
        actions={
          <>
            <PeriodSelect value={period} onChange={setPeriod} />
            <ExportMenu
              fileName={`usage-${data.window.from}-${data.window.to}`}
              load={(format) => exportUsageDashboard(format, data.query)}
            />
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
                {filterBar}
                <UsageOverview data={data} />
              </div>
            ),
          },
          {
            id: "people",
            label: t("tabs.people"),
            content: (
              <div className="space-y-6">
                {filterBar}
                <UsagePeople
                  data={data}
                  onFilter={(next) => setFilters({ ...filters, ...next })}
                />
              </div>
            ),
          },
          {
            id: "steps",
            label: t("tabs.steps"),
            content: <StageCostSection {...data.window} />,
          },
          {
            id: "dates",
            label: t("tabs.dates"),
            content: (
              <div className="space-y-6">
                {filterBar}
                <UsageByDate data={data} />
              </div>
            ),
          },
        ]}
      />
    </PageContainer>
  );
}
