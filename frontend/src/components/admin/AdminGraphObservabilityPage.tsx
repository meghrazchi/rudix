"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { GraphFigures } from "@/components/admin/graph-health/GraphFigures";
import { GraphLimits } from "@/components/admin/graph-health/GraphLimits";
import { periodWindows } from "@/components/admin/insights/period";
import {
  PeriodSelect,
  usePeriod,
} from "@/components/admin/insights/PeriodSelect";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import {
  getGraphObservabilitySnapshot,
  type GraphAlertItem,
} from "@/lib/api/graph-observability";
import { canViewAdminUsage } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

/** Whether the knowledge graph fills up and helps with answers. */
export function AdminGraphObservabilityPage() {
  const t = useTranslations("graphHealth");
  const nav = useTranslations("nav.items");
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  const [period, setPeriod] = usePeriod();
  const { current } = periodWindows(period);
  const health = useQuery({
    queryKey: ["admin", "graph-observability", current],
    queryFn: () => getGraphObservabilitySnapshot(current),
    enabled: allowed,
  });
  if (!allowed || isForbiddenError(health.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedHint")}
          requestId={extractRequestIdFromError(health.error)}
        />
      </PageContainer>
    );
  }
  const { data } = health;
  return (
    <PageContainer>
      <PageHeader
        title={nav("graphHealth.label")}
        description={nav("graphHealth.description")}
        actions={<PeriodSelect value={period} onChange={setPeriod} />}
      />
      <SectionState
        isLoading={health.isPending}
        error={health.error}
        onRetry={() => void health.refetch()}
        isEmpty={data?.graph_enabled === false}
        emptyTitle={t("off")}
        emptyDescription={t("offHint", {
          setting: "ENTERPRISE_GRAPH_ENABLED=true",
        })}
      >
        {data ? (
          <div className="space-y-6">
            <Problems alerts={data.alerts} />
            <GraphFigures data={data} />
            <GraphLimits limits={data.thresholds} />
            <p className="text-app-ink-muted text-sm">
              {t("features")}{" "}
              <Link
                href="/admin/organization/features"
                className="app-focus text-app-accent rounded font-medium hover:underline"
              >
                {nav("features.label")}
              </Link>
            </p>
          </div>
        ) : null}
      </SectionState>
    </PageContainer>
  );
}

/** What went over a limit, or that nothing did. */
function Problems({ alerts }: { alerts: readonly GraphAlertItem[] }) {
  const t = useTranslations("graphHealth");
  if (alerts.length === 0) {
    return <p className="text-app-ink text-base">{t("fine")}</p>;
  }
  return (
    <ul aria-label={t("problems")} className="space-y-1.5">
      {alerts.map((alert) => (
        <li
          key={alert.metric}
          className={
            alert.level === "critical"
              ? "text-app-danger text-base font-medium"
              : "text-app-warning text-base"
          }
        >
          {t.has(`alerts.${alert.metric}`)
            ? t(`alerts.${alert.metric}`)
            : alert.message}
        </li>
      ))}
    </ul>
  );
}
