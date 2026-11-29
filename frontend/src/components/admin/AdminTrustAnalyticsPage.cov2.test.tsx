import { beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

import { AdminTrustAnalyticsPage } from "@/components/admin/AdminTrustAnalyticsPage";
import { ApiClientError } from "@/lib/api/errors";
import type { TrustAnalyticsResponse } from "@/lib/api/trust_analytics";

const mockTrustApi = vi.hoisted(() => ({
  getTrustAnalytics: vi.fn(),
}));

vi.mock("@/lib/api/trust_analytics", () => ({
  getTrustAnalytics: (...args: unknown[]) =>
    mockTrustApi.getTrustAnalytics(...args),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { userId: "a", role: "admin", organizationId: "o" },
    },
  }),
}));

function apiError(status: number) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId: null,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

const baseTrustData: TrustAnalyticsResponse = {
  organization_id: "org-1",
  range: { from: "2026-05-24", to: "2026-06-22" },
  generated_at: "2026-06-23T00:00:00Z",
  total_answers: 120,
  not_found_rate: 0.05,
  avg_confidence_score: 0.78,
  avg_citation_support_score: 0.81,
  avg_verification_support_score: 0.7,
  unsupported_claims_removed_total: 14,
  conflict_detection_rate: 0.08,
  trust_distribution: {
    high_count: 80,
    medium_count: 25,
    low_count: 10,
    warning_count: 3,
    not_found_count: 2,
    high_pct: 0.667,
    medium_pct: 0.208,
    low_pct: 0.083,
    warning_pct: 0.025,
    not_found_pct: 0.017,
  },
  warnings: {
    stale_source_count: 5,
    conflict_count: 9,
    ocr_count: 3,
    extraction_count: 2,
    processing_count: 1,
    evidence_quality_count: 4,
    citation_validation_failed_count: 7,
  },
  daily_trends: [
    {
      date: "2026-06-22",
      answer_count: 10,
      not_found_count: 1,
      not_found_rate: 0.1,
      avg_confidence_score: 0.8,
      avg_citation_support_score: 0.75,
      high_trust_count: 7,
      low_trust_count: 1,
    },
  ],
  langfuse: { enabled: false, traces_linked_count: 0 },
  telemetry_missing: false,
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <AdminTrustAnalyticsPage />
    </QueryClientProvider>,
  );
}

describe("AdminTrustAnalyticsPage cov2", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockTrustApi.getTrustAnalytics.mockResolvedValue(baseTrustData);
  });

  it("renders em dashes for null scores and zeroed distribution widths", async () => {
    mockTrustApi.getTrustAnalytics.mockResolvedValue({
      ...baseTrustData,
      not_found_rate: null,
      avg_confidence_score: null,
      avg_citation_support_score: null,
      avg_verification_support_score: null,
      conflict_detection_rate: null,
      trust_distribution: {
        ...baseTrustData.trust_distribution,
        high_pct: null,
        medium_pct: null,
      },
      warnings: {
        stale_source_count: 0,
        conflict_count: 0,
        ocr_count: 0,
        extraction_count: 0,
        processing_count: 0,
        evidence_quality_count: 0,
        citation_validation_failed_count: 0,
      },
    });
    renderPage();
    await screen.findByTestId("trust-distribution-section");
    const cards = screen.getAllByTestId("trust-metric-card");
    expect(within(cards[1]).getByText("—")).toBeInTheDocument();
    expect(
      within(screen.getByTestId("trust-distribution-section")).getAllByText(
        /\(—\)/,
      ).length,
    ).toBe(2);
  });

  it("singularises the Langfuse trace count and pluralises otherwise", async () => {
    mockTrustApi.getTrustAnalytics.mockResolvedValue({
      ...baseTrustData,
      langfuse: { enabled: true, traces_linked_count: 1 },
    });
    const first = renderPage();
    expect(
      await screen.findByTestId("langfuse-status-badge"),
    ).toHaveTextContent("Langfuse linked · 1 trace");
    expect(screen.getByTestId("langfuse-status-badge")).not.toHaveTextContent(
      "traces",
    );
    first.unmount();
    mockTrustApi.getTrustAnalytics.mockResolvedValue({
      ...baseTrustData,
      langfuse: { enabled: true, traces_linked_count: 3 },
    });
    renderPage();
    await waitFor(() =>
      expect(screen.getByTestId("langfuse-status-badge")).toHaveTextContent(
        "3 traces",
      ),
    );
  });

  it("shows the empty trends message when no day has answers", async () => {
    mockTrustApi.getTrustAnalytics.mockResolvedValue({
      ...baseTrustData,
      daily_trends: [{ ...baseTrustData.daily_trends[0], answer_count: 0 }],
    });
    renderPage();
    expect(
      await screen.findByText("No answer data in the selected range."),
    ).toBeInTheDocument();
  });

  it("shows the no-metrics state when telemetry is missing", async () => {
    mockTrustApi.getTrustAnalytics.mockResolvedValue({
      ...baseTrustData,
      telemetry_missing: true,
    });
    renderPage();
    expect(await screen.findByText("No trust metrics yet")).toBeInTheDocument();
    expect(screen.queryByTestId("trust-distribution-section")).toBeNull();
  });

  it("switches the time range and refetches", async () => {
    renderPage();
    await screen.findByTestId("trust-distribution-section");
    const before = mockTrustApi.getTrustAnalytics.mock.calls.length;
    const group = screen.getByRole("group", { name: "Time range" });
    const buttons = within(group).getAllByRole("button");
    fireEvent.click(buttons[0]);
    await waitFor(() =>
      expect(mockTrustApi.getTrustAnalytics.mock.calls.length).toBeGreaterThan(
        before,
      ),
    );
    const refreshed = within(
      await screen.findByRole("group", { name: "Time range" }),
    ).getAllByRole("button");
    expect(refreshed[0]).toHaveAttribute("aria-pressed", "true");
  });

  it("shows forbidden and error states", async () => {
    mockTrustApi.getTrustAnalytics.mockRejectedValue(apiError(403));
    const first = renderPage();
    await screen.findByLabelText("Forbidden state");
    first.unmount();
    mockTrustApi.getTrustAnalytics.mockRejectedValue(apiError(500));
    const second = renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
    second.unmount();
    mockTrustApi.getTrustAnalytics.mockResolvedValue(null);
    renderPage();
    expect(
      await screen.findByText("Failed to load trust analytics."),
    ).toBeInTheDocument();
  });
});
