"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery, type InfiniteData } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  Badge,
  Card,
  QueryView,
  SECONDARY_BUTTON,
  SelectFilter,
} from "@/components/protect/ui";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { EmptyState } from "@/components/states/EmptyState";
import {
  listAiIssues,
  listAiPolicies,
  type IssueFilters,
} from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import {
  ISSUE_SOURCES,
  ISSUE_STATUSES,
  SEVERITIES,
  THREAT_TYPES,
  type AiIssue,
  type AiIssuePage,
} from "@/lib/schemas/ai-security";

const IssueDrawer = dynamic(() =>
  import("@/components/protect/IssueDrawer").then((m) => m.IssueDrawer),
);

const PAGE_SIZE = 50;
const PERIODS = [1, 7, 30];
const CELL = "p-2 align-top";

type Pages = InfiniteData<AiIssuePage>;
const flatten = (data: Pages): AiIssue[] =>
  data.pages.flatMap((page) => page.items);

/** `initialIssueId`: the issue of a notification link, opened at once. */
export function IssuesPage({ initialIssueId }: { initialIssueId?: string }) {
  const t = useTranslations("protect");
  const format = useFormatter();
  const [filters, setFilters] = useState<IssueFilters>(
    initialIssueId ? {} : { status: "open" },
  );
  const [days, setDays] = useState("");
  // The order at the time of opening: a resolved issue leaves the list, but
  // "next" still goes on from where it was.
  const [open, setOpen] = useState<{ id: string; order: string[] } | null>(
    initialIssueId ? { id: initialIssueId, order: [] } : null,
  );
  const policies = useQuery({
    queryKey: protectKeys.policies,
    queryFn: listAiPolicies,
  });
  const list = useInfiniteList<AiIssuePage, AiIssue>({
    queryKey: protectKeys.issues(filters),
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) =>
      listAiIssues(filters, { cursor, limit: PAGE_SIZE }),
  });

  const set = (name: keyof IssueFilters) => (value: string) =>
    setFilters((before) => ({ ...before, [name]: value || undefined }));
  const setPeriod = (value: string) => {
    setDays(value);
    set("seen_from")(
      value &&
        new Date(Date.now() - Number(value) * 24 * 3600 * 1000).toISOString(),
    );
  };
  const neighbour = ({ id, order }: { id: string; order: string[] }) =>
    [-1, 1].map((step) => {
      const target = order[order.indexOf(id) + step];
      return target ? () => setOpen({ id: target, order }) : undefined;
    });
  const [onPrevious, onNext] = open ? neighbour(open) : [];

  return (
    <Card title={t("nav.issues")} description={t("issues.description")}>
      <div className="mb-4 grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <SelectFilter
          label={t("issues.status")}
          value={filters.status ?? ""}
          options={ISSUE_STATUSES.map((key) => [key, t(`status.${key}`)])}
          onChange={set("status")}
        />
        <SelectFilter
          label={t("issues.severity")}
          value={filters.severity ?? ""}
          options={SEVERITIES.map((key) => [key, t(`severity.${key}`)])}
          onChange={set("severity")}
        />
        <SelectFilter
          label={t("issues.threatType")}
          value={filters.threat_type ?? ""}
          options={THREAT_TYPES.map((key) => [key, t(`threat.${key}`)])}
          onChange={set("threat_type")}
        />
        <SelectFilter
          label={t("issues.source")}
          value={filters.source ?? ""}
          options={ISSUE_SOURCES.map((key) => [key, t(`source.${key}`)])}
          onChange={set("source")}
        />
        <SelectFilter
          label={t("issues.policy")}
          value={filters.policy_id ?? ""}
          options={(policies.data?.items ?? []).map((item) => [
            item.id,
            item.name,
          ])}
          onChange={set("policy_id")}
        />
        <SelectFilter
          label={t("issues.lastSeen")}
          value={days}
          options={PERIODS.map((value) => [
            String(value),
            t("insights.lastDays", { count: value }),
          ])}
          onChange={setPeriod}
        />
      </div>
      <QueryView query={list.query}>
        {(data) =>
          flatten(data).length === 0 ? (
            <EmptyState
              title={t("issues.emptyTitle")}
              description={t("issues.emptyDescription")}
              action={
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  onClick={() => {
                    setDays("");
                    setFilters({});
                  }}
                >
                  {t("issues.clearFilters")}
                </button>
              }
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] text-sm">
                <thead className="border-app-border text-app-ink-muted border-b">
                  <tr>
                    {(
                      [
                        "severity",
                        "issue",
                        "source",
                        "actor",
                        "lastSeen",
                        "status",
                      ] as const
                    ).map((key) => (
                      <th key={key} scope="col" className="p-2 text-start">
                        {t(`issues.${key}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {flatten(data).map((issue) => (
                    <tr key={issue.id} className="border-app-border border-b">
                      <td className={CELL}>
                        <Badge tone={issue.severity}>
                          {t(`severity.${issue.severity}`)}
                        </Badge>
                      </td>
                      <td className={CELL}>
                        <button
                          type="button"
                          onClick={() =>
                            setOpen({
                              id: issue.id,
                              order: list.items.map((item) => item.id),
                            })
                          }
                          className="text-app-accent text-start font-semibold hover:underline"
                        >
                          {issue.title}
                        </button>
                        <p className="text-app-ink-muted text-xs">
                          {t(`threat.${issue.threat_type}`)},{" "}
                          {t("issues.events", { count: issue.event_count })}
                        </p>
                      </td>
                      <td className={CELL}>{t(`source.${issue.source}`)}</td>
                      <td className={CELL}>
                        {issue.actor_label ?? t("common.unknown")}
                      </td>
                      <td className={`${CELL} whitespace-nowrap`}>
                        {format.dateTime(new Date(issue.last_seen_at), {
                          dateStyle: "medium",
                          timeStyle: "short",
                        })}
                      </td>
                      <td className={CELL}>{t(`status.${issue.status}`)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <LoadMoreFooter
                shown={list.items.length}
                total={null}
                hasMore={list.hasMore}
                isLoadingMore={list.isLoadingMore}
                onLoadMore={list.loadMore}
              />
            </div>
          )
        }
      </QueryView>
      {open ? (
        <IssueDrawer
          key={open.id}
          issueId={open.id}
          onPrevious={onPrevious}
          onNext={onNext}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </Card>
  );
}
