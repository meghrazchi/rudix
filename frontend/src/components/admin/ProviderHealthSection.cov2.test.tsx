import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProviderHealthSection } from "@/components/admin/ProviderHealthSection";
import type {
  ProviderHealthCard,
  ProviderObservabilitySnapshot,
} from "@/lib/api/provider-observability";

const mockApi = vi.hoisted(() => ({
  getProviderObservabilitySnapshot: vi.fn(),
}));

vi.mock("@/lib/api/provider-observability", () => ({
  getProviderObservabilitySnapshot: (query?: unknown) =>
    mockApi.getProviderObservabilitySnapshot(query),
}));

const TIME_RANGE = { from: "2026-05-15", to: "2026-06-13" };

function makeCard(
  overrides: Partial<ProviderHealthCard> = {},
): ProviderHealthCard {
  return {
    provider_key: "openai",
    total_events: 100,
    failed_events: 3,
    failure_rate: 0.03,
    timed_out_events: 1,
    timeout_rate: 0.01,
    fallback_events: 2,
    fallback_rate: 0.02,
    retry_events: 5,
    retry_rate: 0.05,
    avg_retry_count: 1.4,
    avg_latency_ms: 820,
    p95_latency_ms: 2100,
    slo_suggestions: [],
    telemetry_missing: false,
    ...overrides,
  };
}

function makeSnapshot(
  providers: ProviderHealthCard[] = [],
  overrides: Partial<ProviderObservabilitySnapshot> = {},
): ProviderObservabilitySnapshot {
  return {
    organization_id: "org-1",
    range: { from: TIME_RANGE.from, to: TIME_RANGE.to },
    generated_at: "2026-06-13T12:00:00Z",
    providers,
    telemetry_missing: providers.length === 0,
    ...overrides,
  };
}

function Wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function renderSection() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ProviderHealthSection timeRange={TIME_RANGE} />
    </QueryClientProvider>,
  );
}

function suggestion(over: Record<string, unknown>) {
  return {
    metric: "failure_rate",
    unit: "ratio",
    current_value: 0.2,
    suggested_threshold: 0.05,
    rationale: "Too many failures",
    ...over,
  };
}

describe("ProviderHealthSection cov2", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("formats SLO suggestions in ms and percent, falling back to raw metric names", async () => {
    mockApi.getProviderObservabilitySnapshot.mockResolvedValue(
      makeSnapshot([
        makeCard({
          slo_suggestions: [
            suggestion({
              metric: "avg_latency_ms",
              unit: "ms",
              current_value: 1234.4,
              suggested_threshold: 800.2,
              rationale: "Slow",
            }),
            suggestion({ metric: "custom_metric", rationale: "Custom" }),
            suggestion({
              metric: "p95_latency_ms",
              unit: "ms",
              current_value: 5000,
              suggested_threshold: 2000,
              rationale: "Tail",
            }),
          ] as never,
        }),
      ]),
    );
    renderSection();
    expect(await screen.findByText(/1234 ms/)).toBeInTheDocument();
    expect(screen.getByText(/suggested ≤ 800 ms/)).toBeInTheDocument();
    expect(screen.getByText(/custom_metric: 20\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/suggested ≤ 5\.0%/)).toBeInTheDocument();
    expect(screen.getByText("Custom")).toBeInTheDocument();
  });

  it("renders placeholders for null rates and omits the retry average", async () => {
    mockApi.getProviderObservabilitySnapshot.mockResolvedValue(
      makeSnapshot([
        makeCard({
          failure_rate: null,
          timeout_rate: Number.NaN,
          fallback_rate: null,
          retry_rate: null,
          avg_retry_count: null,
          avg_latency_ms: null,
          p95_latency_ms: null,
        } as never),
      ]),
    );
    renderSection();
    await screen.findByText("openai");
    expect(screen.getAllByText(/\(—\)/).length).toBe(4);
    expect(screen.getAllByText("—").length).toBe(2);
    expect(screen.queryByText("Avg retries")).toBeNull();
  });

  it("shows an unparsable snapshot timestamp verbatim", async () => {
    mockApi.getProviderObservabilitySnapshot.mockResolvedValue(
      makeSnapshot([makeCard()], { generated_at: "yesterday" }),
    );
    renderSection();
    expect(await screen.findByText("yesterday")).toBeInTheDocument();
  });

  it("refreshes from the header button, with a refreshing label while fetching", async () => {
    mockApi.getProviderObservabilitySnapshot.mockResolvedValue(
      makeSnapshot([makeCard()]),
    );
    renderSection();
    await screen.findByText("openai");
    mockApi.getProviderObservabilitySnapshot.mockReturnValue(
      new Promise(() => {}),
    );
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByRole("button", { name: /Refreshing/ }),
    ).toBeDisabled();
    expect(mockApi.getProviderObservabilitySnapshot).toHaveBeenCalledTimes(2);
  });

  it("retries after a failed load", async () => {
    mockApi.getProviderObservabilitySnapshot.mockRejectedValueOnce(
      new Error("provider down"),
    );
    renderSection();
    await screen.findByText("provider down");
    mockApi.getProviderObservabilitySnapshot.mockResolvedValue(
      makeSnapshot([makeCard()]),
    );
    fireEvent.click(screen.getByRole("button", { name: /retry|try again/i }));
    expect(await screen.findByText("openai")).toBeInTheDocument();
  });
});
