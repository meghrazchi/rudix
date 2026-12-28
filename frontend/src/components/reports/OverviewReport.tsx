"use client";

import { useTranslations } from "next-intl";

import { FigureTile } from "@/components/admin/insights/FigureTile";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { QuestionsChart } from "@/components/reports/QuestionsChart";
import { ReportLink } from "@/components/reports/ReportLink";
import {
  useConflicts,
  useFailedJobs,
  useQuestions,
  useTrust,
  useUsage,
} from "@/components/reports/report-queries";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";

/** The state of the organization, and where a look is worth it. */
export function OverviewReport() {
  const t = useTranslations("reports.overview");
  const trustText = useTranslations("answerQuality.trust");
  const figures = useFigures();
  const { data: trust, ...trustState } = useTrust();
  const { data: questions, ...questionState } = useQuestions();
  const { data: usage, ...usageState } = useUsage();
  const { data: jobs, ...jobState } = useFailedJobs();
  const { data: conflicts, ...conflictState } = useConflicts();

  const levels = trust?.trust_distribution;
  const warnings = trust?.warnings;
  const answers = trust?.total_answers ?? 0;
  const asked = questions?.points.reduce(
    (sum, point) => sum + point.total_queries,
    0,
  );
  // Questions can exist without a record of how well they were answered.
  const noTrust = t(asked ? "notRecorded" : "noQuestions");
  const todo = [
    {
      id: "conflicts",
      count: conflicts?.total ?? 0,
      href: "/reports/permissions-access",
    },
    { id: "jobs", count: jobs?.total ?? 0, href: "/reports/source-health" },
    {
      id: "citations",
      count: warnings?.citation_validation_failed_count ?? 0,
      href: "/reports/answer-quality",
    },
    {
      id: "sources",
      count: warnings
        ? warnings.stale_source_count +
          warnings.ocr_count +
          warnings.extraction_count +
          warnings.processing_count
        : 0,
      href: "/reports/source-health",
    },
  ].filter(({ count }) => count > 0);
  const states = [conflictState, jobState, trustState];

  return (
    <div className="space-y-6">
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <FigureTile
          {...questionState}
          label={t("questions")}
          value={asked ? figures.number(asked) : null}
          emptyHint={t("noQuestions")}
          href="/reports/usage-adoption"
        />
        <FigureTile
          {...trustState}
          label={trustText("highTrust")}
          value={
            levels && answers
              ? figures.percent(levels.high_count / answers)
              : null
          }
          emptyHint={noTrust}
          href="/reports/answer-quality"
        />
        <FigureTile
          {...usageState}
          label={t("people")}
          value={usage ? figures.number(usage.totals.active_users) : null}
          href="/reports/usage-adoption"
        />
        <FigureTile
          {...jobState}
          label={t("failed")}
          value={jobs ? figures.number(jobs.total) : null}
          href="/reports/source-health"
        />
      </div>
      <Section title={t("todo")}>
        <SectionState
          isLoading={states.some(({ loading }) => loading)}
          error={states.find(({ error }) => error)?.error}
          onRetry={() => states.forEach(({ onRetry }) => onRetry())}
        >
          {todo.length > 0 ? (
            <ul className="divide-app-border border-app-border divide-y border-y">
              {todo.map(({ id, count, href }) => (
                <li key={id} className="py-3">
                  <ReportLink href={href}>
                    {t(`actions.${id}`, { count })}
                  </ReportLink>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-app-ink-muted text-sm">{t("nothing")}</p>
          )}
        </SectionState>
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <QuestionsChart />
        <ChartFrame
          kind="bar"
          title={trustText("distribution")}
          summary={trustText("distributionHint", { count: answers })}
          categoryLabel={trustText("level")}
          series={[{ key: "count", label: trustText("answers") }]}
          rows={
            levels && answers
              ? (
                  ["high", "medium", "low", "warning", "not_found"] as const
                ).map((level) => ({
                  category: trustText(`levels.${level}`),
                  values: { count: levels[`${level}_count`] },
                }))
              : []
          }
          isLoading={trustState.loading}
          error={trustState.error}
          onRetry={trustState.onRetry}
          emptyHint={noTrust}
        />
      </div>
    </div>
  );
}
