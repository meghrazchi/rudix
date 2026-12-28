"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Section } from "@/components/admin/insights/Section";
import { monitoringTools } from "@/components/admin/system-health/monitoring-config";
import { SectionState } from "@/components/ui/SectionState";
import { getTopBarNotifications } from "@/lib/api/notifications";
import { queryKeys } from "@/lib/api/query";
import { resolveNotificationsEndpoint } from "@/lib/top-bar";

const SHOWN_ALERTS = 4;

/** Alerts and outside tools that this deployment connected, if any. */
export function MonitoringTools() {
  const t = useTranslations("systemHealth.tools");
  const endpoint = resolveNotificationsEndpoint();
  const tools = monitoringTools();
  return (
    <>
      <Section title={t("alerts")}>
        {endpoint ? (
          <Alerts endpoint={endpoint} />
        ) : (
          <p className="text-app-ink-muted text-sm">
            {t("noFeed", { setting: "NEXT_PUBLIC_TOPBAR_NOTIFICATIONS_URL" })}
          </p>
        )}
      </Section>
      <Section title={t("title")}>
        {tools.length > 0 ? (
          <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
            {tools.map(({ key, href }) => {
              const external = !href.startsWith("/");
              return (
                <li key={key}>
                  <Link
                    href={href}
                    target={external ? "_blank" : undefined}
                    rel={external ? "noreferrer noopener" : undefined}
                    className="app-focus text-app-accent rounded font-medium hover:underline"
                  >
                    {t(`names.${key}`)}
                  </Link>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-app-ink-muted text-sm">
            {t("none", {
              settings:
                "NEXT_PUBLIC_ADMIN_MONITORING_URL, NEXT_PUBLIC_SENTRY_URL, NEXT_PUBLIC_LOGS_URL, NEXT_PUBLIC_METRICS_URL, NEXT_PUBLIC_TRACING_URL",
            })}
          </p>
        )}
      </Section>
    </>
  );
}

function Alerts({ endpoint }: { endpoint: string }) {
  const t = useTranslations("systemHealth.tools");
  const feed = useQuery({
    queryKey: queryKeys.topBar.notifications(endpoint),
    queryFn: () => getTopBarNotifications(endpoint),
  });
  const items = feed.data?.items ?? [];
  return (
    <SectionState
      isLoading={feed.isPending}
      error={feed.error}
      onRetry={() => void feed.refetch()}
    >
      {items.length > 0 ? (
        <ul className="divide-app-border divide-y text-sm">
          {items.slice(0, SHOWN_ALERTS).map((item) => (
            <li key={item.id} className="py-3">
              <p className="text-app-ink font-medium">{item.title}</p>
              <p className="text-app-ink-muted">
                {item.message ? `${item.message} ` : null}
                {item.created_at ? (
                  <RelativeDate value={item.created_at} />
                ) : null}
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-app-ink-muted text-sm">{t("noAlerts")}</p>
      )}
    </SectionState>
  );
}
