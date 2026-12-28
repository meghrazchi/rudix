"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { When } from "@/components/admin/kit/When";
import { SeverityBadge } from "@/components/protect/parts";
import { ProtectPage } from "@/components/protect/ProtectShell";
import {
  DataTable,
  useUrlFilter,
  useUrlState,
  type TableColumn,
} from "@/components/ui";
import { listAiIssues, listAiPolicies } from "@/lib/api/ai-security";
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
const DAYS = ["1", "7", "30"] as const;
const DAY_MS = 24 * 3600 * 1000;

const startOf = (days: string | null) =>
  days ? new Date(Date.now() - Number(days) * DAY_MS).toISOString() : undefined;

/** `initialIssueId`: the issue of a notification link, opened at once. */
export function IssuesPage({ initialIssueId }: { initialIssueId?: string }) {
  const t = useTranslations("protect");
  // The list starts with what is open; "all" stands for no filter.
  const [status, setStatus] = useUrlState(
    "status",
    initialIssueId ? "all" : "open",
    [...ISSUE_STATUSES, "all"],
  );
  const [severity, setSeverity] = useUrlFilter("severity", SEVERITIES);
  const [threat, setThreat] = useUrlFilter("type", THREAT_TYPES);
  const [source, setSource] = useUrlFilter("source", ISSUE_SOURCES);
  const [policy, setPolicy] = useUrlFilter("policy");
  const [days, setDays] = useUrlFilter("days", DAYS);
  // Fixed when chosen, so that all pages of the list start at one moment.
  const [seenFrom, setSeenFrom] = useState(() => startOf(days));
  // The order at the time of opening: a resolved issue leaves the list, but
  // "next" still goes on from where it was.
  const [open, setOpen] = useState<{ id: string; order: string[] } | null>(
    initialIssueId ? { id: initialIssueId, order: [] } : null,
  );
  const policies = useQuery({
    queryKey: protectKeys.policies,
    queryFn: listAiPolicies,
  });
  const filters = {
    status: status === "all" ? undefined : status,
    severity: severity ?? undefined,
    threat_type: threat ?? undefined,
    source: source ?? undefined,
    policy_id: policy ?? undefined,
    seen_from: seenFrom,
  };
  const list = useInfiniteList<AiIssuePage, AiIssue>({
    queryKey: protectKeys.issues(filters),
    pageSize: PAGE_SIZE,
    fetchPage: ({ cursor }) =>
      listAiIssues(filters, { cursor, limit: PAGE_SIZE }),
  });
  const neighbour = ({ id, order }: { id: string; order: string[] }) =>
    [-1, 1].map((step) => {
      const target = order[order.indexOf(id) + step];
      return target ? () => setOpen({ id: target, order }) : undefined;
    });
  const [onPrevious, onNext] = open ? neighbour(open) : [];

  const columns: TableColumn<AiIssue>[] = [
    {
      id: "issue",
      header: t("issues.issue"),
      cell: (issue) => <span className="break-words">{issue.title}</span>,
    },
    {
      id: "type",
      hideOnPhone: true,
      header: t("issues.threatType"),
      cell: (issue) => t(`threat.${issue.threat_type}`),
    },
    {
      id: "severity",
      header: t("issues.severity"),
      cell: (issue) => <SeverityBadge severity={issue.severity} />,
    },
    {
      id: "status",
      header: t("issues.status"),
      cell: (issue) => t(`status.${issue.status}`),
    },
    {
      id: "actor",
      hideOnPhone: true,
      header: t("issues.actor"),
      cell: (issue) => issue.actor_label ?? t("common.unknown"),
    },
    {
      id: "source",
      defaultHidden: true,
      header: t("issues.source"),
      cell: (issue) => t(`source.${issue.source}`),
    },
    {
      id: "events",
      hideOnPhone: true,
      header: t("issues.eventsLabel"),
      align: "end",
      cell: (issue) => issue.event_count,
    },
    {
      id: "lastSeen",
      hideOnPhone: true,
      header: t("issues.lastSeen"),
      cell: (issue) => <When value={issue.last_seen_at} />,
    },
  ];

  return (
    <ProtectPage page="issues" description={t("issues.description")}>
      <DataTable
        label={t("nav.issues")}
        columns={columns}
        storageKey="protect-issues"
        rows={list.items}
        rowId={(issue) => issue.id}
        onRowOpen={(issue) =>
          setOpen({ id: issue.id, order: list.items.map((item) => item.id) })
        }
        filters={[
          {
            id: "status",
            label: t("issues.status"),
            value: status === "all" ? null : status,
            initial: "open",
            onChange: (value) => setStatus((value ?? "all") as typeof status),
            options: ISSUE_STATUSES.map((value) => ({
              value,
              label: t(`status.${value}`),
            })),
          },
          {
            id: "severity",
            label: t("issues.severity"),
            value: severity,
            onChange: (value) => setSeverity(value as typeof severity),
            options: SEVERITIES.map((value) => ({
              value,
              label: t(`severity.${value}`),
            })),
          },
          {
            id: "type",
            label: t("issues.threatType"),
            value: threat,
            onChange: (value) => setThreat(value as typeof threat),
            options: THREAT_TYPES.map((value) => ({
              value,
              label: t(`threat.${value}`),
            })),
          },
          {
            id: "source",
            label: t("issues.source"),
            value: source,
            onChange: (value) => setSource(value as typeof source),
            options: ISSUE_SOURCES.map((value) => ({
              value,
              label: t(`source.${value}`),
            })),
          },
          {
            id: "policy",
            label: t("issues.policy"),
            value: policy,
            onChange: setPolicy,
            options: (policies.data?.items ?? []).map((item) => ({
              value: item.id,
              label: item.name,
            })),
          },
          {
            id: "days",
            label: t("issues.lastSeen"),
            value: days,
            onChange: (value) => {
              setDays(value as typeof days);
              setSeenFrom(startOf(value));
            },
            options: DAYS.map((value) => ({
              value,
              label: t("insights.lastDays", { count: Number(value) }),
            })),
          },
        ]}
        paging={{
          kind: "more",
          shown: list.items.length,
          hasMore: list.hasMore,
          isLoadingMore: list.isLoadingMore,
          onLoadMore: list.loadMore,
        }}
        isLoading={list.query.isPending}
        error={list.query.data ? null : list.query.error}
        onRetry={() => void list.query.refetch()}
        emptyTitle={t("issues.emptyTitle")}
        emptyDescription={t("issues.emptyDescription")}
      />
      {open ? (
        <IssueDrawer
          key={open.id}
          issueId={open.id}
          onPrevious={onPrevious}
          onNext={onNext}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </ProtectPage>
  );
}
