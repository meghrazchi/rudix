"use client";

import { useTranslations } from "next-intl";

import { currentStatus } from "@/components/admin/feedback-review/feedback-values";
import { FigureTable } from "@/components/admin/insights/FigureTable";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Section } from "@/components/admin/insights/Section";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { ReportLink } from "@/components/reports/ReportLink";
import { useReport } from "@/components/reports/use-report";
import { ChartFrame } from "@/components/ui/ChartFrame";
import { SectionState } from "@/components/ui/SectionState";
import { getFeedbackMetrics } from "@/lib/api/feedback";
import { listFeedbackReviewItems } from "@/lib/api/feedback-review";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

/** What people say about answers. */
export function FeedbackReport() {
  const t = useTranslations("reports.feedback");
  const status = useTranslations("adminFeedbackReview.statuses");
  const category = useCategoryLabel();
  const { state } = useAuthSession();
  const items = useReport("feedback-items", () =>
    listFeedbackReviewItems({ limit: 20, offset: 0 }),
  );
  const rows = items.data?.items ?? [];
  return (
    <div className="space-y-6">
      {canViewAdminUsage(state.session?.role) ? <Categories /> : null}
      <Section
        title={t("latest")}
        actions={
          <ReportLink href="/admin/insights/feedback">{t("open")}</ReportLink>
        }
      >
        <SectionState
          isLoading={items.loading}
          error={items.error}
          onRetry={items.onRetry}
          isEmpty={rows.length === 0}
          emptyTitle={t("empty")}
          emptyDescription={t("emptyHint")}
        >
          <FigureTable
            label={t("latest")}
            columns={[
              {
                id: "answer",
                header: t("answer"),
                cell: (row) =>
                  row.message?.content_preview ??
                  row.feedback?.comment ??
                  t("noText"),
              },
              {
                id: "category",
                header: t("category"),
                wideOnly: true,
                cell: (row) =>
                  row.feedback?.category
                    ? category(row.feedback.category)
                    : "-",
              },
              {
                id: "status",
                header: t("status"),
                cell: (row) => status(currentStatus(row.status)),
              },
              {
                id: "given",
                header: t("given"),
                align: "end",
                wideOnly: true,
                cell: (row) => <RelativeDate value={row.created_at} />,
              },
            ]}
            rows={rows}
            rowId={(row) => row.review_id}
          />
        </SectionState>
      </Section>
    </div>
  );
}

/** Counts of the whole organization, which the backend gives to admins only. */
function Categories() {
  const t = useTranslations("reports.feedback");
  const gaps = useTranslations("answerQuality.gaps");
  const category = useCategoryLabel();
  const metrics = useReport("feedback-metrics", (_, days) =>
    getFeedbackMetrics(days),
  );
  const rows = [...(metrics.data?.categories ?? [])]
    .sort((left, right) => right.count - left.count)
    .map((item) => ({ category: category(item.category), count: item.count }));
  return (
    <ChartFrame
      kind="bar"
      title={t("categories", { count: metrics.data?.total_feedback ?? 0 })}
      summary={
        rows[0] ? gaps("categoriesSummary", { category: rows[0].category }) : ""
      }
      categoryLabel={t("category")}
      series={[{ key: "count", label: t("ratings") }]}
      rows={rows.map(({ category: name, count }) => ({
        category: name,
        values: { count },
      }))}
      isLoading={metrics.loading}
      error={metrics.error}
      onRetry={metrics.onRetry}
      emptyHint={t("emptyHint")}
    />
  );
}
