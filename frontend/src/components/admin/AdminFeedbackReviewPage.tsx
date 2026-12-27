"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ConvertDialog } from "@/components/admin/feedback-review/ConvertDialog";
import { FeedbackDrawer } from "@/components/admin/feedback-review/FeedbackDrawer";
import { MoreFilters } from "@/components/admin/feedback-review/MoreFilters";
import {
  REVIEW_STATUSES,
  currentStatus,
  type FeedbackFilters,
} from "@/components/admin/feedback-review/feedback-values";
import { useFeedbackFilters } from "@/components/admin/feedback-review/use-feedback-filters";
import { ExportMenu } from "@/components/admin/insights/ExportMenu";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useCategoryLabel } from "@/components/admin/insights/use-category-label";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlPage } from "@/components/ui/use-url-state";
import { CreateVerifiedAnswerModal } from "@/components/verified-answers/CreateVerifiedAnswerModal";
import { getFeedbackMetrics } from "@/lib/api/feedback";
import {
  exportFeedbackReview,
  listFeedbackReviewItems,
  type FeedbackReviewItemResponse,
  type FeedbackReviewStatus,
} from "@/lib/api/feedback-review";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage, canViewFeedbackReview } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const PAGE_SIZE = 20;
const PERIOD_DAYS = 30;

/** Ratings and comments to work through. */
export function AdminFeedbackReviewPage() {
  const t = useTranslations("adminFeedbackReview");
  const nav = useTranslations("nav.items.feedbackReview");
  const categoryLabel = useCategoryLabel();
  const queryClient = useQueryClient();
  const role = useAuthSession().state.session?.role;
  const allowed = canViewFeedbackReview(role);
  const [filters, setFilters] = useFeedbackFilters();
  const [page, setPage] = useUrlPage();
  const [opened, setOpened] = useState<FeedbackReviewItemResponse | null>(null);
  const [next, setNext] = useState<"test" | "answer" | null>(null);
  const query = {
    ...filters,
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const list = useQuery({
    queryKey: queryKeys.feedbackReview.list(query),
    queryFn: () => listFeedbackReviewItems(query),
    enabled: allowed,
  });
  if (!allowed || isForbiddenError(list.error)) {
    return (
      <PageContainer>
        <ForbiddenState
          title={t("access.restrictedTitle")}
          description={t("access.restrictedDescription")}
          requestId={extractRequestIdFromError(list.error)}
        />
      </PageContainer>
    );
  }
  const change = (changed: FeedbackFilters) => {
    setFilters(changed);
    setPage(1);
  };

  const columns: TableColumn<FeedbackReviewItemResponse>[] = [
    {
      id: "question",
      header: t("table.question"),
      cell: ({ feedback, message }) => (
        <span dir="auto" className="line-clamp-2">
          {feedback?.question_text ??
            message?.content_preview ??
            t("table.noText")}
        </span>
      ),
    },
    {
      id: "rating",
      header: t("fields.rating"),
      cell: ({ feedback }) =>
        feedback
          ? t(`ratings.${feedback.rating === "up" ? "up" : "down"}`)
          : "-",
    },
    {
      id: "category",
      hideOnPhone: true,
      header: t("fields.category"),
      cell: ({ feedback }) =>
        feedback?.category ? categoryLabel(feedback.category) : "-",
    },
    {
      id: "severity",
      hideOnPhone: true,
      header: t("fields.severity"),
      cell: ({ severity }) => (
        <span className={severity === "high" ? "text-app-danger" : undefined}>
          {t(`severities.${severity}`)}
        </span>
      ),
    },
    {
      id: "status",
      header: t("fields.status"),
      cell: ({ status }) => t(`statuses.${currentStatus(status)}`),
    },
    {
      id: "submitted",
      hideOnPhone: true,
      header: t("table.submitted"),
      cell: ({ feedback, created_at }) => (
        <RelativeDate value={feedback?.submitted_at ?? created_at} />
      ),
    },
  ];

  return (
    <ListTemplate
      title={nav("label")}
      description={nav("description")}
      summary={canViewAdminUsage(role) ? <Summary /> : null}
      actions={
        <ExportMenu
          formats={["csv"]}
          fileName="feedback"
          load={() => exportFeedbackReview(filters)}
        />
      }
      overlay={
        opened ? (
          <>
            {next ? null : (
              <FeedbackDrawer
                item={opened}
                onClose={() => setOpened(null)}
                onUpdated={setOpened}
                onConvert={() => setNext("test")}
                onSaveAnswer={() => setNext("answer")}
              />
            )}
            {next === "test" ? (
              <ConvertDialog
                reviewId={opened.review_id}
                onClose={() => setNext(null)}
                onConverted={() => {
                  void queryClient.invalidateQueries({
                    queryKey: queryKeys.feedbackReview.all,
                  });
                  setNext(null);
                  setOpened(null);
                }}
              />
            ) : null}
            {next === "answer" ? (
              <CreateVerifiedAnswerModal
                mode={{ kind: "from-feedback", reviewId: opened.review_id }}
                onClose={() => setNext(null)}
                invalidateKey={["verified-answers"]}
              />
            ) : null}
          </>
        ) : null
      }
    >
      <DataTable
        label={nav("label")}
        columns={columns}
        rows={list.data?.items ?? []}
        rowId={(row) => row.review_id}
        onRowOpen={setOpened}
        storageKey="feedback-review"
        filters={[
          {
            id: "status",
            label: t("fields.status"),
            value: filters.status ?? null,
            onChange: (value) =>
              change({ status: value as FeedbackReviewStatus | null }),
            options: REVIEW_STATUSES.map((value) => ({
              value,
              label: t(`statuses.${value}`),
            })),
          },
          {
            id: "rating",
            label: t("fields.rating"),
            value: filters.rating ?? null,
            onChange: (value) =>
              change({ rating: value as "up" | "down" | null }),
            options: (["down", "up"] as const).map((value) => ({
              value,
              label: t(`ratings.${value}`),
            })),
          },
        ]}
        toolbarActions={<MoreFilters filters={filters} onChange={change} />}
        isLoading={list.isPending}
        error={list.error}
        onRetry={() => void list.refetch()}
        emptyTitle={t("table.empty")}
        emptyDescription={t("table.emptyHint")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: list.data?.total ?? 0,
          onPageChange: setPage,
        }}
      />
    </ListTemplate>
  );
}

/** What people rated lately, in one sentence; nothing when not known. */
function Summary() {
  const t = useTranslations("adminFeedbackReview.summary");
  const categoryLabel = useCategoryLabel();
  const metrics = useQuery({
    queryKey: [...queryKeys.feedbackReview.all, "metrics", PERIOD_DAYS],
    queryFn: () => getFeedbackMetrics(PERIOD_DAYS),
  });
  if (!metrics.data) return null;
  // Ratings without a category are counted as one, which says nothing.
  const top = metrics.data.categories.find(
    ({ category }) => category !== "uncategorized",
  );
  return (
    <p className="text-app-ink-muted text-sm">
      {t("ratings", { count: metrics.data.total_feedback, days: PERIOD_DAYS })}
      {top
        ? ` ${t("top", { category: categoryLabel(top.category), count: top.count })}`
        : null}
    </p>
  );
}
