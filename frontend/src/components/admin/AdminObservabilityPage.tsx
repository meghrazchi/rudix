"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { periodWindows } from "@/components/admin/insights/period";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { HealthFigures } from "@/components/admin/system-health/HealthFigures";
import { HealthTab } from "@/components/admin/system-health/HealthTab";
import { ProviderHealth } from "@/components/admin/system-health/ProviderHealth";
import { SectionState } from "@/components/ui/SectionState";
import { getObservabilitySnapshot } from "@/lib/api/observability";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

/** Whether requests, AI calls and document processing work as they should. */
export function AdminObservabilityPage() {
  const t = useTranslations("systemHealth");
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  const [period, setPeriod] = usePeriod();
  const { current } = periodWindows(period);
  const snapshot = useQuery({
    queryKey: queryKeys.admin.observability(current),
    queryFn: () => getObservabilitySnapshot(current),
    enabled: allowed,
  });
  return (
    <HealthTab
      queries={[snapshot]}
      allowed={allowed}
      controls={<PeriodSelect value={period} onChange={setPeriod} />}
    >
      <SectionState
        isLoading={snapshot.isPending}
        error={snapshot.error}
        onRetry={() => void snapshot.refetch()}
      >
        {snapshot.data ? <HealthFigures data={snapshot.data} /> : null}
      </SectionState>
      <ProviderHealth title={t("providers.title")} window={current} />
    </HealthTab>
  );
}
