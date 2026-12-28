"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useRuleText } from "@/components/admin/ai-response-policy/use-rule-text";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter, useUrlPage } from "@/components/ui/use-url-state";
import {
  listPolicyEvaluationLogs,
  type PolicyEvaluationLogResponse,
  type PolicyOutcome,
} from "@/lib/api/ai-response-policy";
import { queryKeys } from "@/lib/api/query";

const PAGE_SIZE = 25;
const OUTCOMES = ["allowed", "warned", "blocked"] as const;
const logId = (log: PolicyEvaluationLogResponse) => log.log_id;

/** What the rules did with recent questions. */
export function PolicyDecisions() {
  const t = useTranslations("adminAnswerRules");
  const ruleText = useRuleText();
  const [outcome, setOutcome] = useUrlFilter<string>("outcome", OUTCOMES);
  const [page, setPage] = useUrlPage();
  const params = {
    ...(outcome ? { outcome: outcome as PolicyOutcome } : {}),
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  };
  const query = useQuery({
    queryKey: queryKeys.aiResponsePolicy.logs(params),
    queryFn: () => listPolicyEvaluationLogs(params),
  });
  const columns = useMemo<TableColumn<PolicyEvaluationLogResponse>[]>(
    () => [
      {
        id: "question",
        header: t("decisions.question"),
        cell: (log) => (
          <span className="line-clamp-2 break-words">
            {log.question_preview ?? t("decisions.noQuestion")}
          </span>
        ),
      },
      {
        id: "outcome",
        header: t("test.result"),
        cell: (log) => (
          <StateText
            label={t(`outcomes.${log.outcome}`)}
            tone={log.outcome === "allowed" ? "neutral" : "warning"}
          />
        ),
      },
      {
        id: "why",
        header: t("decisions.why"),
        cell: (log) =>
          [...log.violated_rules, ...log.warning_flags]
            .map(ruleText)
            .join(" ") || "-",
      },
      {
        id: "when",
        header: t("decisions.when"),
        cell: (log) => <When value={log.created_at} />,
      },
      {
        id: "confidence",
        header: t("test.confidence"),
        cell: (log) => log.confidence_score?.toFixed(2) ?? "-",
        align: "end",
        defaultHidden: true,
      },
      {
        id: "citations",
        header: t("test.citations"),
        cell: (log) => log.citation_count ?? "-",
        align: "end",
        defaultHidden: true,
      },
    ],
    [ruleText, t],
  );
  return (
    <AdminTable
      label={t("decisions.title")}
      columns={columns}
      rows={query.data?.items ?? []}
      rowId={logId}
      rowLabel={logId}
      filters={[
        {
          id: "outcome",
          label: t("test.result"),
          options: OUTCOMES.map((value) => ({
            value,
            label: t(`outcomes.${value}`),
          })),
          value: outcome,
          onChange: (value) => {
            setOutcome(value);
            setPage(1);
          },
        },
      ]}
      paging={{
        kind: "pages",
        page,
        pageSize: PAGE_SIZE,
        total: query.data?.total ?? 0,
        onPageChange: setPage,
      }}
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
      emptyTitle={t("decisions.empty")}
      emptyDescription={t("decisions.emptyHint")}
    />
  );
}
