import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { StageCostSection } from "@/components/admin/usage/StageCostSection";
import type { UsageStageCostsResponse } from "@/lib/api/admin-usage";
import { ApiClientError } from "@/lib/api/errors";

const mockApi = vi.hoisted(() => ({ getUsageStageCosts: vi.fn() }));

vi.mock("@/lib/api/admin-usage", async (importOriginal) => {
  const original =
    await importOriginal<typeof import("@/lib/api/admin-usage")>();
  return {
    ...original,
    getUsageStageCosts: (query: unknown) => mockApi.getUsageStageCosts(query),
  };
});

vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({
    data,
  }: {
    data: Array<{ label: string; value: number }>;
  }) => (
    <ul data-testid="stage-chart">
      {data.map((d) => (
        <li key={d.label}>{`${d.label}:${d.value}`}</li>
      ))}
    </ul>
  ),
}));

function apiError(status: number): ApiClientError {
  return new ApiClientError({
    status,
    code: status === 429 ? "rate_limited" : "forbidden",
    message: "x",
    details: null,
    requestId: "req-1",
    userMessage: status === 429 ? "Too many requests." : "Forbidden.",
    actionMessage: "Try again.",
    retryable: status === 429,
  });
}

const RESPONSE: UsageStageCostsResponse = {
  organization_id: "org-1",
  from_date: "2026-11-01",
  to_date: "2026-11-28",
  question_count: 4,
  cancelled_count: 1,
  unrecorded_breakdown_count: 2,
  total_cost_usd: 0.4,
  cost_per_question_usd: 0.1,
  stages: [
    {
      stage: "generate",
      prompt_tokens: 1200,
      completion_tokens: 300,
      cost_usd: 0.3,
      estimated: true,
      run_count: 5,
      cached_tokens: 640,
      cache_write_tokens: 320,
      call_count: 9,
    },
    {
      stage: "verifier",
      prompt_tokens: 400,
      completion_tokens: 60,
      cost_usd: 0.1,
      estimated: false,
      run_count: 2,
      cached_tokens: 0,
      cache_write_tokens: 0,
      call_count: 1,
    },
    {
      stage: "retrieve",
      prompt_tokens: 35,
      completion_tokens: 0,
      cost_usd: null,
      estimated: false,
      run_count: 5,
      cached_tokens: 0,
      cache_write_tokens: 0,
      call_count: 1,
    },
    {
      stage: "mystery",
      prompt_tokens: 1,
      completion_tokens: 0,
      cost_usd: null,
      estimated: false,
      run_count: 1,
      cached_tokens: 0,
      cache_write_tokens: 0,
      call_count: 1,
    },
  ],
  plans: [
    {
      plan_key: "business",
      question_count: 3,
      cancelled_count: 1,
      cost_usd: 0.35,
      cost_per_question_usd: 0.1167,
    },
    {
      plan_key: "manual",
      question_count: 1,
      cancelled_count: 0,
      cost_usd: 0.05,
      cost_per_question_usd: 0.05,
    },
  ],
};

function renderSection() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <StageCostSection from="2026-11-01" to="2026-11-28" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("StageCostSection", () => {
  it("asks for the selected window and renders stages, chart, and plans", async () => {
    mockApi.getUsageStageCosts.mockResolvedValue(RESPONSE);
    renderSection();
    await waitFor(() =>
      expect(screen.getAllByText("Answer generation").length).toBeGreaterThan(
        0,
      ),
    );
    expect(mockApi.getUsageStageCosts).toHaveBeenCalledWith({
      from: "2026-11-01",
      to: "2026-11-28",
    });
    const [costChart, tokenChart] = screen.getAllByTestId("stage-chart");
    expect(costChart).toHaveTextContent("Answer generation:0.3");
    // Stages without a cost are not in the cost chart.
    expect(costChart).not.toHaveTextContent("Query embeddings");
    // R12-01: the token chart covers every stage with tokens.
    expect(screen.getByText("Tokens per stage")).toBeInTheDocument();
    expect(tokenChart).toHaveTextContent("Answer generation:1500");
    expect(tokenChart).toHaveTextContent("Query embeddings:35");
    expect(
      screen.getByRole("columnheader", { name: "Cached tokens" }),
    ).toBeInTheDocument();
    expect(screen.getByText("640")).toBeInTheDocument();
    // R12-04: cache writes per stage and the cached share of LLM prompt tokens
    // (640 of 1601: the embedding stage is left out of the denominator).
    expect(
      screen.getByRole("columnheader", { name: "Cache writes" }),
    ).toBeInTheDocument();
    expect(screen.getByText("320")).toBeInTheDocument();
    expect(screen.getByText("Cached input share")).toBeInTheDocument();
    expect(screen.getByText(/^40(\.0)?%$/)).toBeInTheDocument();
    expect(screen.getByText("Query embeddings")).toBeInTheDocument();
    expect(screen.getByText("mystery")).toBeInTheDocument();
    expect(screen.getByText("Estimated")).toBeInTheDocument();
    expect(screen.getByText("business")).toBeInTheDocument();
    expect(screen.getByText("Manual plan")).toBeInTheDocument();
    expect(
      screen.getByText(/2 questions were answered before/),
    ).toBeInTheDocument();
  });

  it("shows no cached share without prompt tokens", async () => {
    mockApi.getUsageStageCosts.mockResolvedValue({
      ...RESPONSE,
      stages: [{ ...RESPONSE.stages[3], prompt_tokens: 0 }],
    });
    renderSection();
    await waitFor(() =>
      expect(screen.getByText("Cached input share")).toBeInTheDocument(),
    );
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(0);
  });

  it("shows no cached share when only embedding stages ran", async () => {
    mockApi.getUsageStageCosts.mockResolvedValue({
      ...RESPONSE,
      stages: [RESPONSE.stages[2]],
    });
    renderSection();
    await waitFor(() =>
      expect(screen.getByText("Cached input share")).toBeInTheDocument(),
    );
    expect(screen.getAllByText("N/A").length).toBeGreaterThan(0);
  });

  it("shows the loading state", () => {
    mockApi.getUsageStageCosts.mockReturnValue(new Promise(() => {}));
    renderSection();
    expect(screen.getByLabelText("Loading stage costs")).toBeInTheDocument();
  });

  it("shows the empty state without chat activity", async () => {
    mockApi.getUsageStageCosts.mockResolvedValue({
      ...RESPONSE,
      question_count: 0,
      cancelled_count: 0,
      stages: [],
      plans: [],
    });
    renderSection();
    await waitFor(() =>
      expect(
        screen.getByText("No chat activity in this range"),
      ).toBeInTheDocument(),
    );
  });

  it("says when no provider reported a cost", async () => {
    mockApi.getUsageStageCosts.mockResolvedValue({
      ...RESPONSE,
      unrecorded_breakdown_count: 0,
      stages: [RESPONSE.stages[2]],
    });
    renderSection();
    await waitFor(() =>
      expect(
        screen.getByText(/No provider reported a cost/),
      ).toBeInTheDocument(),
    );
    expect(screen.queryByText(/answered before/)).not.toBeInTheDocument();
  });

  it("shows the forbidden state on 403", async () => {
    mockApi.getUsageStageCosts.mockRejectedValue(apiError(403));
    renderSection();
    await waitFor(() =>
      expect(screen.getByText("Stage costs unavailable")).toBeInTheDocument(),
    );
  });

  it("shows the rate-limit state on 429", async () => {
    mockApi.getUsageStageCosts.mockRejectedValue(apiError(429));
    renderSection();
    await waitFor(() =>
      expect(screen.getByText(/Too many requests/i)).toBeInTheDocument(),
    );
  });
});
