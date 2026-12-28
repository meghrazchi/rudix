"use client";

import { useReport } from "@/components/reports/use-report";
import { getUsageDashboard } from "@/lib/api/admin-usage";
import { listConflicts } from "@/lib/api/conflicts";
import { listConnectorConnections } from "@/lib/api/connectors";
import { listFailedJobs } from "@/lib/api/failed-jobs";
import {
  getQueryAnalyticsTrends,
  listKnowledgeGaps,
} from "@/lib/api/query-analytics";
import { getTrustAnalytics } from "@/lib/api/trust_analytics";

export const useTrust = () => useReport("trust", getTrustAnalytics);
export const useQuestions = () =>
  useReport("questions", getQueryAnalyticsTrends);
export const useUsage = () => useReport("usage", getUsageDashboard);
export const useFailedJobs = () =>
  useReport("failed-jobs", () =>
    listFailedJobs({ status: "failed", page_size: 20 }),
  );
export const useConflicts = () =>
  useReport("conflicts", () =>
    listConflicts({ status: "open", page_size: 100 }),
  );
export const useConnectors = () =>
  useReport("connectors", listConnectorConnections);
export const useGaps = () =>
  useReport("gaps", () => listKnowledgeGaps({ status: "open", limit: 20 }));
