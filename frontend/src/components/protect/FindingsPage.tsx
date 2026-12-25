"use client";

import Link from "next/link";
import { useState } from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  Badge,
  Card,
  MutationError,
  QueryView,
  SECONDARY_BUTTON,
  SelectFilter,
} from "@/components/protect/ui";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { EmptyState } from "@/components/states/EmptyState";
import {
  listContentDetectors,
  listFindings,
  reviewFinding,
  type FindingFilters,
} from "@/lib/api/content-protection";
import { queryKeys } from "@/lib/api/query";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import {
  FINDING_STATUSES,
  type ContentFinding,
  type ContentFindingPage,
} from "@/lib/schemas/content-protection";
import { useEffectivePermissions } from "@/lib/use-permissions";

const PAGE_SIZE = 50;
const SHOWN_PLACES = 5;

function Finding({
  finding,
  canManage,
}: {
  finding: ContentFinding;
  canManage: boolean;
}) {
  const t = useTranslations("protect");
  const format = useFormatter();
  const queryClient = useQueryClient();
  const review = useMutation({
    mutationFn: (status: "open" | "accepted") =>
      reviewFinding(finding.id, status),
    onSuccess: () =>
      Promise.all(
        [queryKeys.protect.findingLists, queryKeys.protect.scanInsights].map(
          (queryKey) => queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
  const places = finding.locations
    .slice(0, SHOWN_PLACES)
    .map((place) =>
      place.page === null
        ? t("findings.chunk", { number: (place.chunk_index ?? 0) + 1 })
        : t("findings.page", { number: place.page }),
    );
  const more = finding.locations.length - places.length;
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-4">
      <div className="min-w-0 space-y-1 text-sm">
        <p className="font-semibold break-words">
          {finding.document_name ? (
            <Link
              href={`/documents/${finding.document_id}`}
              className="text-[#3525cd] hover:underline"
            >
              {finding.document_name}
            </Link>
          ) : (
            t("findings.hiddenDocument")
          )}
        </p>
        <p>
          {finding.detector_name}:{" "}
          {t("findings.matches", { count: finding.match_count })}
        </p>
        {places.length > 0 ? (
          <p className="text-xs text-[#5f5b72]">
            {places.join(", ")}
            {more > 0 ? ` ${t("findings.morePlaces", { count: more })}` : ""}
          </p>
        ) : null}
        <p className="text-xs text-[#5f5b72]">
          {t("issues.lastSeen")}:{" "}
          {format.dateTime(new Date(finding.last_seen_at), {
            dateStyle: "medium",
          })}
        </p>
        <MutationError error={review.error} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {finding.over_shared ? (
          <Badge tone="high">{t("findings.overShared")}</Badge>
        ) : null}
        {finding.document_restricted_from_ai ? (
          <Badge tone="medium">{t("findings.restricted")}</Badge>
        ) : null}
        <Badge>{t(`confidence.${finding.confidence}`)}</Badge>
        <Badge>{t(`findingStatus.${finding.status}`)}</Badge>
        {canManage && finding.status !== "remediated" ? (
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={review.isPending}
            onClick={() =>
              review.mutate(finding.status === "open" ? "accepted" : "open")
            }
          >
            {finding.status === "open"
              ? t("findings.accept")
              : t("findings.reopen")}
          </button>
        ) : null}
      </div>
    </li>
  );
}

/** Where sensitive content is: counts and places, never the matched text. */
export function FindingsPage() {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [filters, setFilters] = useState<FindingFilters>({ status: "open" });
  const detectors = useQuery({
    queryKey: queryKeys.protect.detectors,
    queryFn: listContentDetectors,
  });
  const list = useInfiniteList<ContentFindingPage, ContentFinding>({
    queryKey: queryKeys.protect.findings(filters),
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) =>
      listFindings(filters, { cursor, limit: PAGE_SIZE }),
  });
  const set = (name: keyof FindingFilters) => (value: string) =>
    setFilters((before) => ({ ...before, [name]: value || undefined }));

  return (
    <Card title={t("nav.findings")} description={t("findings.description")}>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        <SelectFilter
          label={t("issues.status")}
          value={filters.status ?? ""}
          options={FINDING_STATUSES.map((key) => [
            key,
            t(`findingStatus.${key}`),
          ])}
          onChange={set("status")}
        />
        <SelectFilter
          label={t("findings.detector")}
          value={filters.detector_id ?? ""}
          options={(detectors.data ?? []).map((item) => [item.id, item.name])}
          onChange={set("detector_id")}
        />
        <SelectFilter
          label={t("findings.confidence")}
          value={filters.confidence ?? ""}
          options={(["high", "medium"] as const).map((key) => [
            key,
            t(`confidence.${key}`),
          ])}
          onChange={set("confidence")}
        />
        <label className="flex items-center gap-2 self-end pb-2 text-sm font-semibold">
          <input
            type="checkbox"
            checked={filters.over_shared ?? false}
            onChange={(event) =>
              setFilters({
                ...filters,
                over_shared: event.target.checked || undefined,
              })
            }
          />
          {t("findings.onlyOverShared")}
        </label>
      </div>
      <QueryView<InfiniteData<ContentFindingPage>> query={list.query}>
        {({ pages }) =>
          pages[0].items.length === 0 ? (
            <EmptyState
              title={t("findings.emptyTitle")}
              description={t("findings.emptyDescription")}
            />
          ) : (
            <>
              <ul className="divide-y divide-[#ece9f7]">
                {list.items.map((finding) => (
                  <Finding
                    key={finding.id}
                    finding={finding}
                    canManage={canManage}
                  />
                ))}
              </ul>
              <LoadMoreFooter
                shown={list.items.length}
                total={null}
                hasMore={list.hasMore}
                isLoadingMore={list.isLoadingMore}
                onLoadMore={list.loadMore}
              />
            </>
          )
        }
      </QueryView>
    </Card>
  );
}
