import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminObservabilityPage } from "@/components/admin/AdminObservabilityPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  snapshot: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/components/admin/ProviderHealthSection", () => ({
  ProviderHealthSection: ({ timeRange }: { timeRange: { from: string } }) => (
    <div data-testid="providers">{timeRange.from}</div>
  ),
}));
vi.mock("@/lib/api/observability", () => ({
  getObservabilitySnapshot: (q: unknown) => m.snapshot(q),
}));

function snapshot(over: Record<string, unknown> = {}) {
  return {
    generated_at: "not-a-date",
    range: { from: "2026-01-01", to: "2026-01-30" },
    api_metrics: {
      telemetry_missing: false,
      total_requests: 1000,
      failed_requests: 10,
      error_rate: 0.01,
      avg_latency_ms: 120.4,
      p95_latency_ms: Number.NaN,
    },
    llm_metrics: {
      telemetry_missing: false,
      total_events: 50,
      failed_events: 5,
      error_rate: 0.5,
      avg_latency_ms: null,
      top_models: [
        { model_name: "gpt-a", event_count: 40, error_count: 3 },
        { model_name: "gpt-b", event_count: 10, error_count: 0 },
      ],
    },
    indexing_metrics: {
      telemetry_missing: false,
      total_jobs: 20,
      succeeded_jobs: 18,
      failed_jobs: 2,
      in_progress_jobs: 0,
      success_rate: 0.9,
    },
    storage_metrics: {
      total_documents: 100,
      indexed_documents: 80,
      failed_documents: 20,
      pending_documents: 0,
      total_chunks: 5000,
    },
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminObservabilityPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.snapshot.mockResolvedValue(snapshot());
});

describe("AdminObservabilityPage cov2", () => {
  it("renders degraded and healthy badges with detail lists and fallbacks", async () => {
    renderPage();
    await screen.findByText("gpt-a");
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getByText("(3 errors)")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("120 ms")).toBeInTheDocument();
    expect(screen.getAllByText("Degraded").length).toBeGreaterThanOrEqual(3);
    expect(screen.getAllByText("Healthy").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("link", { name: /View failed/ })).toHaveAttribute(
      "href",
      "/admin/documents",
    );
    expect(screen.getByRole("link", { name: /Review failed/ })).toHaveAttribute(
      "href",
      "/admin/documents",
    );
    expect(screen.getByTestId("providers")).toBeInTheDocument();
  });

  it("renders missing telemetry notices and healthy storage", async () => {
    m.snapshot.mockResolvedValue(
      snapshot({
        api_metrics: {
          telemetry_missing: true,
          total_requests: 0,
          failed_requests: 0,
          error_rate: null,
          avg_latency_ms: null,
          p95_latency_ms: null,
        },
        llm_metrics: {
          telemetry_missing: true,
          total_events: 0,
          failed_events: 0,
          error_rate: null,
          avg_latency_ms: null,
          top_models: [],
        },
        indexing_metrics: {
          telemetry_missing: true,
          total_jobs: 0,
          succeeded_jobs: 0,
          failed_jobs: 0,
          in_progress_jobs: 0,
          success_rate: null,
        },
        storage_metrics: {
          total_documents: 0,
          indexed_documents: 0,
          failed_documents: 0,
          pending_documents: 0,
          total_chunks: 0,
        },
      }),
    );
    renderPage();
    await screen.findByTestId("providers");
    expect(screen.getAllByText("No data").length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByRole("link", { name: /View failed/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Review failed/ })).toBeNull();
  });

  it.each([
    [0.99, "Healthy"],
    [null, "No data"],
  ])("badges the pipeline card for success rate %s", async (rate, label) => {
    m.snapshot.mockResolvedValue(
      snapshot({
        indexing_metrics: {
          telemetry_missing: false,
          total_jobs: 1,
          succeeded_jobs: 1,
          failed_jobs: 0,
          in_progress_jobs: 0,
          success_rate: rate,
        },
      }),
    );
    renderPage();
    await screen.findByTestId("providers");
    const card = screen
      .getByRole("heading", { name: "Indexing pipeline" })
      .closest("article") as HTMLElement;
    expect(within(card).getByText(label)).toBeInTheDocument();
  });

  it("switches time range and refreshes", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("gpt-a");
    const before = m.snapshot.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "7 days" }));
    await waitFor(() =>
      expect(m.snapshot.mock.calls.length).toBeGreaterThan(before),
    );
    const range = m.snapshot.mock.calls.at(-1)![0];
    const days =
      (Date.parse(range.to) - Date.parse(range.from)) / (24 * 3600 * 1000);
    expect(days).toBe(6);
    await user.click(screen.getByRole("button", { name: "90 days" }));
    await waitFor(() => {
      const r = m.snapshot.mock.calls.at(-1)![0];
      expect((Date.parse(r.to) - Date.parse(r.from)) / 86400000).toBe(89);
    });
    const n = m.snapshot.mock.calls.length;
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(m.snapshot.mock.calls.length).toBeGreaterThan(n),
    );
  });

  it("requests whole UTC days whatever the local time", async () => {
    // 01:30 in Berlin (00:30 UTC) on 30 November: a 90-day window from there crosses the
    // end of daylight saving time on 25 October, where local and UTC dates disagree.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-30T00:30:00Z"));
    try {
      const user = userEvent.setup();
      renderPage();
      await screen.findByText("gpt-a");
      await user.click(screen.getByRole("button", { name: "90 days" }));
      await waitFor(() =>
        expect(m.snapshot.mock.calls.at(-1)![0]).toMatchObject({
          from: "2026-09-02",
          to: "2026-11-30",
        }),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("omits the model list when no models were used", async () => {
    m.snapshot.mockResolvedValue(
      snapshot({
        llm_metrics: {
          telemetry_missing: false,
          total_events: 1,
          failed_events: 0,
          error_rate: 0,
          avg_latency_ms: 10,
          top_models: [],
        },
      }),
    );
    renderPage();
    await screen.findByTestId("providers");
    expect(screen.queryByText("gpt-a")).toBeNull();
    expect(screen.getByText("10 ms")).toBeInTheDocument();
  });

  it("formats a valid timestamp", async () => {
    m.snapshot.mockResolvedValue(
      snapshot({ generated_at: "2026-01-30T10:00:00Z" }),
    );
    renderPage();
    expect(
      await screen.findByText(
        new Date("2026-01-30T10:00:00Z").toLocaleString(),
      ),
    ).toBeInTheDocument();
  });

  it("shows loading, error with retry, and the restricted state", async () => {
    const user = userEvent.setup();
    m.snapshot.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(screen.getByText(/Loading/)).toBeInTheDocument();
    first.unmount();

    m.snapshot.mockRejectedValueOnce(new Error("snap down"));
    const second = renderPage();
    await screen.findByText("snap down");
    m.snapshot.mockResolvedValue(snapshot());
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("gpt-a");
    second.unmount();

    m.role = "member";
    m.snapshot.mockClear();
    renderPage();
    expect(m.snapshot).not.toHaveBeenCalled();
    expect(within(document.body).queryByText("gpt-a")).toBeNull();
  });
});
