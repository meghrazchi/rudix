"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { useUrlPage, useUrlState } from "@/components/ui/use-url-state";
import { KnowledgeCard } from "@/components/verified-answers/KnowledgeCard";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  listVerifiedAnswers,
  type VerifiedAnswerStatus,
} from "@/lib/api/verified-answers";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

import { ANSWER_STATUSES } from "./verified-answers-format";

const PAGE_SIZE = 20;

type Props = {
  collectionId?: string;
  defaultStatus?: VerifiedAnswerStatus;
  showStatusFilter?: boolean;
  /** In the address, for lists that share a page (one per tab). */
  paramPrefix?: string;
};

/** Answers as a list of titles; each one opens in place. */
export function KnowledgeCardList({
  collectionId,
  defaultStatus,
  showStatusFilter = true,
  paramPrefix = "",
}: Props) {
  const t = useTranslations("verifiedAnswers");
  const [chosen, setStatus] = useUrlState<VerifiedAnswerStatus | "">(
    "status",
    defaultStatus ?? "",
    ANSWER_STATUSES,
  );
  const status = showStatusFilter ? chosen : (defaultStatus ?? "");
  const [searchQuery, setSearchQuery] = useUrlState(`${paramPrefix}q`, "");
  const [pageNumber, setPageNumber] = useUrlPage(`${paramPrefix}page`);
  const page = pageNumber - 1;
  const setPage = (index: number) => setPageNumber(index + 1);
  const search = useDebouncedValue(searchQuery.trim());

  const queryKey = [
    "verified-answers",
    { status, collectionId, query: search, offset: page * PAGE_SIZE },
  ];
  const query = useQuery({
    queryKey,
    queryFn: () =>
      listVerifiedAnswers({
        status: status || undefined,
        collection_id: collectionId,
        query: search || undefined,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
    placeholderData: keepPreviousData,
  });
  const total = query.data?.total ?? 0;
  const pageCount = Math.ceil(total / PAGE_SIZE);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="w-full sm:w-80">
          <Input
            type="search"
            aria-label={t("search")}
            placeholder={t("search")}
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setPage(0);
            }}
          />
        </div>
        {showStatusFilter ? (
          <div className="w-44">
            <Field hideLabel label={t("filterStatus")}>
              <Select
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value as VerifiedAnswerStatus | "");
                  setPage(0);
                }}
              >
                <option value="">{t("allStatuses")}</option>
                {ANSWER_STATUSES.map((value) => (
                  <option key={value} value={value}>
                    {t(`status.${value}`)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        ) : null}
      </div>

      {query.error ? (
        <ErrorState
          title={t("errorTitle")}
          description={getApiErrorMessage(query.error)}
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : !query.data ? (
        <LoadingState title={t("loading")} />
      ) : query.data.items.length === 0 ? (
        search ? (
          <EmptyState
            title={t("noMatch")}
            action={
              <Button onClick={() => setSearchQuery("")}>
                {t("clearSearch")}
              </Button>
            }
          />
        ) : (
          <EmptyState title={t("emptyTitle")} description={t("emptyHint")} />
        )
      ) : (
        <>
          <ul
            aria-label={t("listLabel")}
            className="divide-app-border border-app-border divide-y border-y"
          >
            {query.data.items.map((answer) => (
              <li key={answer.answer_id}>
                <KnowledgeCard
                  answer={answer}
                  queryKey={queryKey}
                  defaultOpen={query.data.items.length === 1}
                />
              </li>
            ))}
          </ul>
          {pageCount > 1 ? (
            <div className="text-app-ink-muted flex flex-wrap items-center justify-between gap-3 text-sm">
              <p>{t("count", { n: total })}</p>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  onClick={() => setPage(page - 1)}
                  disabled={page === 0}
                >
                  {t("previous")}
                </Button>
                <span>{t("pageOf", { page: page + 1, total: pageCount })}</span>
                <Button
                  size="sm"
                  onClick={() => setPage(page + 1)}
                  disabled={page + 1 >= pageCount}
                >
                  {t("next")}
                </Button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
