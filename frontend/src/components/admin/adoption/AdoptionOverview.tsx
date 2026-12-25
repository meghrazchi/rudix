"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import type { DateWindow } from "@/components/admin/insights/period";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { useRoleLabel } from "@/components/admin/insights/use-role-label";
import { peakRow } from "@/components/admin/overview/overview-data";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import {
  getUsageAdoptionCharts,
  getUsageAdoptionSummary,
} from "@/lib/api/usage-adoption";
import type { UsageAdoptionQuery } from "@/lib/schemas/usage-adoption";

type Bar = { name: string; value: number };

const barRows = (bars: readonly Bar[]) =>
  bars.map(({ name, value }) => ({ category: name, values: { value } }));

const largest = (bars: readonly Bar[]) =>
  bars.reduce((best, bar) => (bar.value > best.value ? bar : best));

/** Who uses Rudix, how often, and which features. */
export function AdoptionOverview({
  window,
  previous,
  role,
}: {
  window: DateWindow;
  previous: DateWindow;
  role: string | null;
}) {
  const t = useTranslations("adminUsageAdoption");
  const chart = useTranslations("adminOverview.charts");
  const empty = useTranslations("adminOverview.empty");
  const figures = useFigures();
  const roleLabel = useRoleLabel();
  const query = (dates: DateWindow): UsageAdoptionQuery =>
    role ? { ...dates, role } : { ...dates };
  const now = query(window);
  const before = query(previous);
  const summary = useQuery({
    queryKey: queryKeys.admin.usageAdoptionSummary(now),
    queryFn: () => getUsageAdoptionSummary(now),
  });
  const earlier = useQuery({
    queryKey: queryKeys.admin.usageAdoptionSummary(before),
    queryFn: () => getUsageAdoptionSummary(before),
  });
  const charts = useQuery({
    queryKey: queryKeys.admin.usageAdoptionCharts(now),
    queryFn: () => getUsageAdoptionCharts(now),
  });

  const { data } = summary;
  const tile = (
    key: "active_users" | "new_users" | "returning_users" | "questions_asked",
    label: string,
  ) => (
    <FigureTile
      label={label}
      loading={summary.isPending}
      error={summary.error}
      onRetry={() => void summary.refetch()}
      value={data?.active_users ? figures.number(data[key]) : null}
      change={figures.growth(
        data?.[key] ?? null,
        earlier.data?.[key] ?? null,
        "up",
      )}
      emptyHint={empty("people")}
    />
  );
  const featureName = (area: string) =>
    t.has(`features.${area}`) ? t(`features.${area}`) : area;

  function plots() {
    if (!charts.data) return null;
    const people = charts.data.active_users_series.map((point) => ({
      category: figures.day(point.date),
      values: { value: point.active_users },
    }));
    const used = people.some((row) => row.values.value > 0);
    const peak = used ? peakRow(people, "value") : null;
    const perPerson = charts.data.questions_per_user.map((row) => ({
      name: row.bucket,
      value: row.user_count,
    }));
    const asked = perPerson.some((bar) => bar.value > 0);
    const features = Object.entries(charts.data.feature_usage)
      .map(([area, value]) => ({ name: featureName(area), value }))
      .sort((left, right) => right.value - left.value);
    const roles = charts.data.role_adoption_comparison;
    const activeRoles = roles.some((row) => row.active_users > 0);
    return (
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartFrame
          kind="line"
          title={chart("people")}
          summary={
            peak
              ? chart("peoplePeak.day", {
                  day: peak.category,
                  count: peak.values.value as number,
                })
              : ""
          }
          categoryLabel={chart("day")}
          series={[{ key: "value", label: t("metrics.activeUsers") }]}
          rows={used ? people : []}
          formatValue={figures.number}
          emptyHint={empty("people")}
        />
        <ChartFrame
          kind="bar"
          title={t("charts.questionsPerUser")}
          summary={
            asked
              ? t("charts.questionsSummary", {
                  bucket: largest(perPerson).name,
                })
              : ""
          }
          categoryLabel={t("charts.questions")}
          series={[{ key: "value", label: t("charts.people") }]}
          rows={asked ? barRows(perPerson) : []}
          formatValue={figures.number}
          emptyHint={empty("questions")}
        />
        <ChartFrame
          kind="bar"
          title={t("charts.featureUsage")}
          summary={
            features.length > 0
              ? t("charts.featureSummary", { feature: features[0].name })
              : ""
          }
          categoryLabel={t("charts.feature")}
          series={[{ key: "value", label: t("charts.uses") }]}
          rows={barRows(features)}
          formatValue={figures.number}
          emptyHint={empty("people")}
        />
        <ChartFrame
          kind="bar"
          title={t("charts.roleAdoption")}
          summary={t("charts.roleSummary")}
          categoryLabel={t("filters.role")}
          series={[
            { key: "all", label: t("charts.members") },
            { key: "active", label: t("metrics.activeUsers") },
          ]}
          rows={
            activeRoles
              ? roles.map((row) => ({
                  category: roleLabel(row.role),
                  values: { all: row.user_count, active: row.active_users },
                }))
              : []
          }
          formatValue={figures.number}
          emptyHint={empty("people")}
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        {tile("active_users", t("metrics.activeUsers"))}
        {tile("new_users", t("metrics.newUsers"))}
        {tile("returning_users", t("metrics.returningUsers"))}
        {tile("questions_asked", t("metrics.questionsAsked"))}
      </div>
      <SectionState
        isLoading={charts.isPending}
        error={charts.error}
        onRetry={() => void charts.refetch()}
      >
        {plots()}
      </SectionState>
      {data ? (
        <Section title={t("more")}>
          <FactList
            facts={[
              ...(
                [
                  ["documentsUploaded", data.documents_uploaded],
                  ["collectionsUsed", data.collections_used],
                  ["connectorsUsed", data.connectors_used],
                  ["citationClicks", data.citation_clicks],
                  ["trustPanelOpens", data.trust_panel_opens],
                  ["feedbackSubmitted", data.feedback_submitted],
                  ["savedAnswers", data.saved_answers],
                  ["invitationsSent", data.invitations_sent],
                  ["invitationsAccepted", data.invitations_accepted],
                ] as const
              ).map(([key, value]) => ({
                label: t(`metrics.${key}`),
                value: figures.number(value),
              })),
              {
                label: t("metrics.onboardingCompletionRate"),
                value:
                  data.onboarding_completion_rate === null
                    ? null
                    : figures.percent(data.onboarding_completion_rate),
              },
            ]}
          />
        </Section>
      ) : null}
    </div>
  );
}
