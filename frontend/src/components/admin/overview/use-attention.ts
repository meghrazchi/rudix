"use client";

import { useQueries, type UseQueryOptions } from "@tanstack/react-query";

import { sourceStatus } from "@/components/connectors/source-status";
import { listAgentApprovals } from "@/lib/api/agent";
import { getBillingCapabilities, getBillingPlanInfo } from "@/lib/api/billing";
import { listConflicts } from "@/lib/api/conflicts";
import { listConnectorConnections } from "@/lib/api/connectors";
import { isApiClientError } from "@/lib/api/errors";
import { listFeedbackReviewItems } from "@/lib/api/feedback-review";
import { getStatusSnapshot } from "@/lib/api/incidents";
import { queryKeys } from "@/lib/api/query";
import { getAdminQuotaUsage } from "@/lib/api/quotas";
import type { NavItemKey } from "@/lib/navigation/definition";

export type AttentionKey =
  | "incidents"
  | "limitsReached"
  | "payment"
  | "failedJobs"
  | "sources"
  | "limitsNear"
  | "approvals"
  | "conflicts"
  | "feedback";

export type AttentionItem = {
  key: AttentionKey;
  count: number;
  severity: "danger" | "warning";
  /** The page where it is solved. */
  href: string;
};

type Check = {
  /** Asked only for people who can open this page. */
  page: NavItemKey;
  options: Pick<UseQueryOptions, "queryKey" | "queryFn"> & {
    select: (data: unknown) => AttentionItem[];
  };
  /** False when this deployment has no such feature. */
  available?: () => boolean;
};

function check<Data>(
  page: NavItemKey,
  queryKey: readonly unknown[],
  queryFn: () => Promise<Data>,
  select: (data: Data) => AttentionItem[],
  available?: () => boolean,
): Check {
  return {
    page,
    available,
    options: {
      queryKey,
      queryFn,
      select: (data) => select(data as Data).filter((item) => item.count > 0),
    },
  };
}

const ONE = { limit: 1, offset: 0 };
const PENDING = { ...ONE, status: "pending" };
const NEW_FEEDBACK = { ...ONE, status: "new" as const };

const CHECKS: readonly Check[] = [
  check(
    "incidents",
    queryKeys.admin.statusSnapshot,
    getStatusSnapshot,
    (status) => [
      {
        key: "incidents",
        count: status.active_incidents.length,
        severity: "danger",
        href: "/admin/system/incidents",
      },
      {
        key: "failedJobs",
        count: status.open_failed_job_count,
        severity: "warning",
        href: "/admin/sources/processing?tab=failed",
      },
    ],
  ),
  check(
    "limits",
    queryKeys.quotas.usage,
    getAdminQuotaUsage,
    ({ quota_usage: usage }) => {
      const reached = usage.filter(
        (item) => item.over_hard_limit || item.over_soft_limit,
      );
      const near = usage.filter(
        (item) => item.near_limit && !reached.includes(item),
      );
      const href = "/admin/organization/limits";
      return [
        {
          key: "limitsReached",
          count: reached.length,
          severity: "danger",
          href,
        },
        { key: "limitsNear", count: near.length, severity: "warning", href },
      ];
    },
  ),
  check(
    "billing",
    queryKeys.billing.plan,
    getBillingPlanInfo,
    (plan) => [
      {
        key: "payment",
        count: plan.status === "past_due" ? 1 : 0,
        severity: "danger",
        href: "/admin/organization/billing",
      },
    ],
    () => getBillingCapabilities().planEnabled,
  ),
  check(
    "manageConnectors",
    queryKeys.connectorConnections,
    listConnectorConnections,
    ({ items }) => [
      {
        key: "sources",
        count: items.filter((item) => sourceStatus(item) === "attention")
          .length,
        severity: "warning",
        href: "/admin/sources/connectors",
      },
    ],
  ),
  check(
    "agentSettings",
    queryKeys.agent.approvals(PENDING),
    () => listAgentApprovals(PENDING),
    ({ total }) => [
      {
        key: "approvals",
        count: total,
        severity: "warning",
        href: "/workspace/agent",
      },
    ],
  ),
  check(
    "roles",
    [...queryKeys.adminPermissions.conflicts, "open-count"],
    () => listConflicts({ status: "open", page_size: 1 }),
    ({ total }) => [
      {
        key: "conflicts",
        count: total,
        severity: "warning",
        href: "/admin/people/roles?tab=access",
      },
    ],
  ),
  check(
    "feedbackReview",
    queryKeys.feedbackReview.list(NEW_FEEDBACK),
    () => listFeedbackReviewItems(NEW_FEEDBACK),
    ({ total }) => [
      {
        key: "feedback",
        count: total,
        severity: "warning",
        href: "/admin/insights/feedback",
      },
    ],
  ),
];

/** A feature that is off or not allowed is no failure of the overview. */
function isNotApplicable(error: unknown): boolean {
  return (
    isApiClientError(error) && (error.status === 403 || error.status === 404)
  );
}

/** What needs action now, most urgent first; every check stands on its own. */
export function useAttention(canOpen: (page: NavItemKey) => boolean) {
  const checks = CHECKS.filter(
    (item) => canOpen(item.page) && (item.available?.() ?? true),
  );
  const results = useQueries({
    queries: checks.map(({ options }) => ({ ...options, staleTime: 60_000 })),
  });
  const failed = results.filter(
    (result) => result.isError && !isNotApplicable(result.error),
  );
  const items = results.flatMap((result) => result.data ?? []);
  return {
    hasChecks: checks.length > 0,
    isLoading: results.some((result) => result.isPending),
    failedCount: failed.length,
    retry: () => failed.forEach((result) => void result.refetch()),
    items: [
      ...items.filter((item) => item.severity === "danger"),
      ...items.filter((item) => item.severity === "warning"),
    ],
  };
}
