"use client";

import { useState } from "react";
import { Plus } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { Tabs } from "@/components/ui/Tabs";
import { CreateVerifiedAnswerModal } from "@/components/verified-answers/CreateVerifiedAnswerModal";
import { KnowledgeCard } from "@/components/verified-answers/KnowledgeCard";
import { KnowledgeCardList } from "@/components/verified-answers/KnowledgeCardList";
import { answerAccess } from "@/components/verified-answers/verified-answers-format";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listVerifiedAnswers,
  type VerifiedAnswerListResponse,
  type VerifiedAnswerResponse,
  type VerifiedAnswerStatus,
} from "@/lib/api/verified-answers";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import { usePermissions } from "@/lib/use-permissions";

const PUBLISHED_PAGE_SIZE = 50;

/** The number of answers in a status, for a tab; undefined when there are none. */
function useStatusCount(status: VerifiedAnswerStatus): number | undefined {
  const { data } = useQuery({
    queryKey: ["verified-answers", { status }],
    queryFn: () => listVerifiedAnswers({ status, limit: 1 }),
  });
  return data?.total || undefined;
}

/** Review queue and upkeep of the verified answers. */
export function AdminVerifiedAnswersPage() {
  const t = useTranslations("verifiedAnswers");
  const tNav = useTranslations("nav.items.verifiedAnswers");
  const { isReviewer } = answerAccess(usePermissions().role);
  const [showCreate, setShowCreate] = useState(false);
  const pendingCount = useStatusCount("pending_review");
  const deprecatedCount = useStatusCount("deprecated");

  if (!isReviewer) {
    return <ForbiddenState />;
  }

  return (
    <ListTemplate
      title={tNav("label")}
      description={tNav("description")}
      actions={
        <Button
          variant="primary"
          icon={<Plus aria-hidden="true" className="h-4 w-4" />}
          onClick={() => setShowCreate(true)}
        >
          {t("newAnswer")}
        </Button>
      }
      overlay={
        showCreate ? (
          <CreateVerifiedAnswerModal
            mode={{ kind: "manual" }}
            onClose={() => setShowCreate(false)}
            invalidateKey={["verified-answers"]}
          />
        ) : null
      }
    >
      <Tabs
        label={t("admin.tabsLabel")}
        tabs={[
          {
            id: "pending",
            label: t("status.pending_review"),
            count: pendingCount,
            content: (
              <KnowledgeCardList
                key="pending"
                paramPrefix="pending_"
                defaultStatus="pending_review"
                showStatusFilter={false}
              />
            ),
          },
          {
            id: "all",
            label: t("admin.all"),
            content: <KnowledgeCardList key="all" showStatusFilter />,
          },
          { id: "stale", label: t("admin.stale"), content: <StaleAnswers /> },
          {
            id: "deprecated",
            label: t("status.deprecated"),
            count: deprecatedCount,
            content: (
              <KnowledgeCardList
                key="deprecated"
                paramPrefix="deprecated_"
                defaultStatus="deprecated"
                showStatusFilter={false}
              />
            ),
          },
        ]}
      />
    </ListTemplate>
  );
}

const STALE_KEY = ["verified-answers", "published-all", { paged: true }];

function StaleAnswers() {
  const t = useTranslations("verifiedAnswers");
  // Published answers in offset pages with `total` and load more (R07-06); the
  // stale filter runs over the loaded pages and the footer says how many.
  const published = useInfiniteList<
    VerifiedAnswerListResponse,
    VerifiedAnswerResponse
  >({
    queryKey: STALE_KEY,
    pageSize: PUBLISHED_PAGE_SIZE,
    fetchPage: ({ offset }) =>
      listVerifiedAnswers({
        status: "published",
        limit: PUBLISHED_PAGE_SIZE,
        offset,
      }),
  });

  if (published.query.isLoading) {
    return <LoadingState title={t("loading")} />;
  }
  if (published.query.error) {
    return (
      <ErrorState
        title={t("errorTitle")}
        description={getApiErrorMessage(published.query.error)}
        error={published.query.error}
        onRetry={() => void published.query.refetch()}
      />
    );
  }
  const stale = published.items.filter((answer) => answer.is_stale);
  return (
    <div className="space-y-4">
      {stale.length === 0 ? (
        <EmptyState title={t("admin.staleEmpty")} />
      ) : (
        <>
          <p className="text-app-ink-muted text-sm">
            {t("admin.staleCount", { n: stale.length })}
          </p>
          <ul
            aria-label={t("listLabel")}
            className="divide-app-border border-app-border divide-y border-y"
          >
            {stale.map((answer) => (
              <li key={answer.answer_id}>
                <KnowledgeCard answer={answer} queryKey={STALE_KEY} />
              </li>
            ))}
          </ul>
        </>
      )}
      <LoadMoreFooter
        shown={published.items.length}
        total={published.total}
        hasMore={published.hasMore}
        isLoadingMore={published.isLoadingMore}
        onLoadMore={published.loadMore}
      />
    </div>
  );
}
