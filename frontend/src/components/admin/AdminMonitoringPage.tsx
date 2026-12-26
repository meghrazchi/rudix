"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { FactList } from "@/components/admin/insights/FactList";
import { FigureTable } from "@/components/admin/insights/FigureTable";
import { FigureTile } from "@/components/admin/insights/FigureTile";
import { periodWindows } from "@/components/admin/insights/period";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Section } from "@/components/admin/insights/Section";
import { useFigures } from "@/components/admin/insights/use-figures";
import { HealthTab } from "@/components/admin/system-health/HealthTab";
import { signalLimits } from "@/components/admin/system-health/monitoring-config";
import { MonitoringTools } from "@/components/admin/system-health/MonitoringTools";
import {
  auditProblems,
  type Problem,
  type RiskKind,
} from "@/components/admin/system-health/risk-signals";
import { SectionState } from "@/components/ui/SectionState";
import { getUsageSummary, listAuditLogs } from "@/lib/api/admin-usage";
import { listDocuments } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const FAILED_DOCUMENTS = {
  limit: 8,
  offset: 0,
  status: "failed",
  sort_by: "updated_at",
  sort_order: "desc",
} as const;
const LOG_ENTRIES = 60;
const SHOWN = 12;

/** Slow and weak answers, failed documents and tests of the last 30 days. */
export function AdminMonitoringPage() {
  const t = useTranslations("systemHealth.services");
  const figures = useFigures();
  const allowed = canViewAdminUsage(useAuthSession().state.session?.role);
  const { current } = periodWindows("30d");
  const limits = signalLimits();
  const usageParams = { ...current, granularity: "day" } as const;
  const logParams = { ...current, limit: LOG_ENTRIES, offset: 0 };
  const documents = useQuery({
    queryKey: queryKeys.documents.list(FAILED_DOCUMENTS),
    queryFn: () => listDocuments(FAILED_DOCUMENTS),
    enabled: allowed,
  });
  const usage = useQuery({
    queryKey: queryKeys.admin.usage(usageParams),
    queryFn: () => getUsageSummary(usageParams),
    enabled: allowed,
  });
  const log = useQuery({
    queryKey: queryKeys.admin.auditLogs(logParams),
    queryFn: () => listAuditLogs(logParams),
    enabled: allowed,
  });

  const logged = (log.data?.items ?? []).flatMap((event) =>
    auditProblems(event, limits),
  );
  const failedDocuments = (documents.data?.items ?? []).map(
    (document): Problem => ({
      id: document.document_id,
      kind: "document",
      name: document.filename,
      detail: document.error_message ?? null,
      at: document.updated_at,
      href: `/documents/${encodeURIComponent(document.document_id)}`,
    }),
  );
  const problems = [...failedDocuments, ...logged]
    .sort((left, right) => Date.parse(right.at) - Date.parse(left.at))
    .slice(0, SHOWN);
  const count = (kind: RiskKind) =>
    log.data
      ? figures.number(logged.filter((item) => item.kind === kind).length)
      : null;
  const logTile = {
    loading: log.isPending,
    error: log.error,
    onRetry: () => void log.refetch(),
  };
  const failedTotal = documents.data?.total;
  const totals = usage.data?.totals;

  return (
    <HealthTab allowed={allowed} queries={[documents, usage, log]}>
      <div className="grid gap-4 min-[420px]:grid-cols-2 xl:grid-cols-4">
        <FigureTile
          label={t("failedDocuments")}
          value={
            typeof failedTotal === "number" ? figures.number(failedTotal) : null
          }
          href="/admin/sources/processing?tab=failed"
          loading={documents.isPending}
          error={documents.error}
          onRetry={() => void documents.refetch()}
        />
        <FigureTile
          {...logTile}
          label={t("slow", { seconds: figures.seconds(limits.latencyMs) })}
          value={count("slow")}
        />
        <FigureTile
          {...logTile}
          label={t("weak", { share: figures.percent(limits.confidence) })}
          value={count("weak")}
        />
        <FigureTile
          {...logTile}
          label={t("failedTests")}
          value={count("evaluation")}
          href="/evaluations"
        />
      </div>
      <Section
        title={t("problems")}
        description={t("problemsHint", { count: LOG_ENTRIES })}
      >
        <SectionState
          isLoading={documents.isPending || log.isPending}
          error={documents.error ?? log.error}
          onRetry={() => {
            void documents.refetch();
            void log.refetch();
          }}
          isEmpty={problems.length === 0}
          emptyTitle={t("empty")}
          emptyDescription={t("emptyHint")}
        >
          <FigureTable
            label={t("problems")}
            columns={[
              {
                id: "what",
                header: t("what"),
                cell: (row) => (
                  <Link
                    href={row.href}
                    className="app-focus rounded hover:underline"
                  >
                    {row.name ?? t(`kinds.${row.kind}`)}
                  </Link>
                ),
              },
              {
                id: "detail",
                header: t("detail"),
                cell: (row) => row.detail ?? t(`kinds.${row.kind}`),
                wideOnly: true,
              },
              {
                id: "when",
                header: t("when"),
                align: "end",
                cell: (row) => <RelativeDate value={row.at} />,
              },
            ]}
            rows={problems}
            rowId={(row) => row.id}
          />
        </SectionState>
      </Section>
      <Section title={t("averages")}>
        <SectionState
          isLoading={usage.isPending}
          error={usage.error}
          onRetry={() => void usage.refetch()}
        >
          {totals ? (
            <FactList
              facts={[
                {
                  label: t("latency"),
                  value:
                    typeof totals.avg_latency_ms === "number"
                      ? figures.seconds(totals.avg_latency_ms)
                      : null,
                },
                {
                  label: t("confidence"),
                  value:
                    typeof totals.avg_confidence === "number"
                      ? figures.percent(totals.avg_confidence)
                      : null,
                },
                { label: t("cost"), value: figures.money(totals.cost_usd) },
                {
                  label: t("events"),
                  value: figures.number(totals.event_count),
                },
              ]}
            />
          ) : null}
        </SectionState>
      </Section>
      {allowed ? <MonitoringTools /> : null}
    </HealthTab>
  );
}
