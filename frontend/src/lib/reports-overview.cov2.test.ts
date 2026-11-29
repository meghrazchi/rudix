import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  usage: vi.fn(),
  summary: vi.fn(),
  trends: vi.fn(),
  trust: vi.fn(),
  failed: vi.fn(),
  conflicts: vi.fn(),
  gaps: vi.fn(),
  feedbackMetrics: vi.fn(),
  feedbackItems: vi.fn(),
  connectors: vi.fn(),
  quality: vi.fn(),
}));

vi.mock("@/lib/api/admin-usage", () => ({ getUsageDashboard: api.usage }));
vi.mock("@/lib/api/conflicts", () => ({ listConflicts: api.conflicts }));
vi.mock("@/lib/api/failed-jobs", () => ({ listFailedJobs: api.failed }));
vi.mock("@/lib/api/query-analytics", () => ({
  getQueryAnalyticsSummary: api.summary,
  getQueryAnalyticsTrends: api.trends,
  listKnowledgeGaps: api.gaps,
}));
vi.mock("@/lib/api/trust_analytics", () => ({ getTrustAnalytics: api.trust }));
vi.mock("@/lib/api/feedback", () => ({
  getFeedbackMetrics: api.feedbackMetrics,
}));
vi.mock("@/lib/api/feedback-review", () => ({
  listFeedbackReviewItems: api.feedbackItems,
}));
vi.mock("@/lib/api/connectors", () => ({
  listConnectorConnections: api.connectors,
}));
vi.mock("@/lib/api/answer-quality", () => ({
  getAnswerQualityReport: api.quality,
}));

import { DEFAULT_REPORT_FILTERS } from "@/lib/reports";
import {
  buildRecommendedActions,
  calculateOverviewKpis,
  getReportsOverview,
  reportDateRange,
  type ReportsOverviewData,
} from "@/lib/reports-overview";

const empty: ReportsOverviewData = {
  usage: null,
  analytics: null,
  trends: null,
  trust: null,
  failedJobs: null,
  conflicts: null,
  gaps: null,
  feedbackMetrics: null,
  feedbackItems: null,
  connectors: null,
  answerQuality: null,
  unavailable: [],
};

describe("calculateOverviewKpis fallbacks", () => {
  it("returns zeros when every source is missing", () => {
    expect(calculateOverviewKpis(empty)).toEqual({
      questions: 0,
      trustedAnswers: 0,
      lowConfidence: 0,
      citationIssues: 0,
      sourcesNeedingReview: 0,
      activeUsers: 0,
      failedIndexingJobs: 0,
      permissionConflicts: 0,
    });
  });

  it("falls back to usage totals and trust distribution", () => {
    const kpis = calculateOverviewKpis({
      ...empty,
      usage: {
        totals: {
          questions_asked: 7,
          active_users: 2,
          failed_indexing_jobs: 3,
        },
      } as never,
      trust: {
        trust_distribution: { high_count: 1, low_count: 6 },
        warnings: {
          citation_validation_failed_count: 0,
          stale_source_count: 0,
          ocr_count: 0,
          extraction_count: 0,
          processing_count: 0,
        },
      } as never,
    });
    expect(kpis).toMatchObject({
      questions: 7,
      lowConfidence: 6,
      failedIndexingJobs: 3,
      activeUsers: 2,
      trustedAnswers: 1,
      sourcesNeedingReview: 0,
    });
  });
});

describe("buildRecommendedActions", () => {
  const zero = calculateOverviewKpis(empty);

  it("returns nothing when there are no issues", () => {
    expect(buildRecommendedActions(zero)).toEqual([]);
  });

  it("includes only the actions whose counts are positive", () => {
    expect(buildRecommendedActions({ ...zero, citationIssues: 2 })).toEqual([
      {
        id: "citations",
        count: 2,
        priority: "Medium",
        href: "/reports/answer-quality",
      },
    ]);
    expect(
      buildRecommendedActions({
        ...zero,
        failedIndexingJobs: 1,
        sourcesNeedingReview: 4,
      }).map((a) => a.id),
    ).toEqual(["indexing", "sources"]);
  });
});

describe("reportDateRange", () => {
  it("returns an empty range for non-numeric presets", () => {
    expect(reportDateRange("custom")).toEqual({});
  });

  it("uses the current date by default", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-03-10T08:00:00Z"));
    try {
      expect(reportDateRange("1d")).toEqual({
        from: "2026-03-10",
        to: "2026-03-10",
      });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("getReportsOverview", () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) {
      fn.mockReset();
      fn.mockResolvedValue({ ok: true });
    }
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-03-10T08:00:00Z"));
  });

  it("loads every section with the filters translated to API params", async () => {
    const result = await getReportsOverview({
      ...DEFAULT_REPORT_FILTERS,
      date: "7d",
      model: "gpt-x",
      collection: "col-1",
      confidence: "low",
    });
    vi.useRealTimers();
    const range = { from: "2026-03-04", to: "2026-03-10" };
    expect(api.usage).toHaveBeenCalledWith({ ...range, model: "gpt-x" });
    expect(api.summary).toHaveBeenCalledWith(range);
    expect(api.trends).toHaveBeenCalledWith(range);
    expect(api.trust).toHaveBeenCalledWith(range);
    expect(api.failed).toHaveBeenCalledWith({ status: "failed", page_size: 1 });
    expect(api.conflicts).toHaveBeenCalledWith({
      status: "open",
      page_size: 100,
    });
    expect(api.gaps).toHaveBeenCalledWith({ status: "open", limit: 5 });
    expect(api.feedbackMetrics).toHaveBeenCalledWith(7);
    expect(api.feedbackItems).toHaveBeenCalledWith({ limit: 20, offset: 0 });
    expect(api.quality).toHaveBeenCalledWith({
      ...range,
      collection_id: "col-1",
      confidence: "low",
      page_size: 50,
    });
    expect(result.unavailable).toEqual([]);
    expect(result.usage).toEqual({ ok: true });
    expect(result.answerQuality).toEqual({ ok: true });
  });

  it("omits 'all' filters and defaults feedback to 30 days for all-time", async () => {
    await getReportsOverview({ ...DEFAULT_REPORT_FILTERS, date: "all" });
    vi.useRealTimers();
    expect(api.usage).toHaveBeenCalledWith({ model: undefined });
    expect(api.feedbackMetrics).toHaveBeenCalledWith(30);
    expect(api.quality).toHaveBeenCalledWith({
      collection_id: undefined,
      confidence: undefined,
      page_size: 50,
    });
  });

  it("returns partial data and names the unavailable sections", async () => {
    api.usage.mockRejectedValue(new Error("x"));
    api.trust.mockRejectedValue(new Error("x"));
    api.connectors.mockRejectedValue(new Error("x"));
    const result = await getReportsOverview(DEFAULT_REPORT_FILTERS);
    vi.useRealTimers();
    expect(result.usage).toBeNull();
    expect(result.trust).toBeNull();
    expect(result.connectors).toBeNull();
    expect(result.analytics).toEqual({ ok: true });
    expect(result.unavailable).toEqual(["usage", "trust", "connectors"]);
  });
});
