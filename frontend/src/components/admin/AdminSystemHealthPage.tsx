"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useFigures } from "@/components/admin/insights/use-figures";
import { ComponentTable } from "@/components/admin/system-health/ComponentTable";
import { HealthTab } from "@/components/admin/system-health/HealthTab";
import { SectionState } from "@/components/ui/SectionState";
import { isApiClientError } from "@/lib/api/errors";
import { getHealth, getReadiness } from "@/lib/api/health";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { publicEnv } from "@/lib/public-env";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { useAuthSession } from "@/lib/use-auth-session";

const REFRESH_MS = Math.max(
  0,
  Number.parseInt(
    publicEnv(
      "NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS",
      process.env.NEXT_PUBLIC_ADMIN_HEALTH_REFRESH_INTERVAL_MS,
    ) ?? "",
    10,
  ) || 0,
);

/** Whether the API and every part it depends on answer. */
export function AdminSystemHealthPage() {
  const t = useTranslations("systemHealth.components");
  const figures = useFigures();
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  // Health checks have no realtime event: poll while visible, never in a hidden tab.
  const refetchInterval = useRealtimeAwareInterval(REFRESH_MS || false, {
    covered: false,
  });
  const checks = {
    enabled: allowed,
    refetchInterval,
    refetchIntervalInBackground: false,
  };
  const api = useQuery({
    queryKey: queryKeys.health.status,
    queryFn: getHealth,
    ...checks,
  });
  const parts = useQuery({
    queryKey: queryKeys.health.readiness,
    queryFn: getReadiness,
    ...checks,
  });
  // With a required part down the API answers 503 without naming the part.
  const partDown =
    !api.error && isApiClientError(parts.error) && parts.error.status === 503;
  const failed = parts.data?.failed_dependencies?.length ?? 0;

  return (
    <HealthTab
      allowed={allowed}
      queries={[api, parts]}
      controls={
        <p className="text-app-ink-muted text-sm">
          {t("checked")} <RelativeDate value={parts.data?.timestamp} />
          {REFRESH_MS
            ? `, ${t("every", { interval: figures.seconds(REFRESH_MS) })}`
            : null}
        </p>
      }
    >
      {partDown ? (
        <p role="alert" className="text-app-danger text-base font-medium">
          {t("down")}
        </p>
      ) : (
        <SectionState
          isLoading={api.isPending || parts.isPending}
          error={api.error ?? parts.error}
          onRetry={() => {
            void api.refetch();
            void parts.refetch();
          }}
        >
          <p
            className={
              failed
                ? "text-app-danger text-base font-medium"
                : "text-app-ink text-base"
            }
          >
            {t("summary", { count: failed })}
          </p>
          <ComponentTable parts={parts.data?.dependencies ?? {}} />
        </SectionState>
      )}
    </HealthTab>
  );
}
