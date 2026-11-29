import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { ModelProfileComparisonPanel } from "@/components/evaluations/model-profile-comparison";

const api = vi.hoisted(() => ({
  getModelProfileComparisonReport: vi.fn(),
  listBenchmarkSuites: vi.fn(),
  triggerBenchmarkRun: vi.fn(),
}));

vi.mock("@/lib/api/evaluations", () => api);

function profile(name: string, over: Record<string, unknown> = {}) {
  return {
    provider_profile: name,
    provider_type: null,
    run_count: 1,
    latest_run_id: null,
    retrieval_hit_rate: null,
    citation_accuracy_score: null,
    faithfulness_score: null,
    answer_relevance_score: null,
    not_found_rate: null,
    latency_ms_average: null,
    cost_usd_total: null,
    local_model_metrics: null,
    ...over,
  };
}

function report(over: Record<string, unknown> = {}) {
  return {
    organization_id: "org-1",
    evaluation_set_id: null,
    profiles: [
      profile("cloud_baseline", {
        provider_type: "openai",
        run_count: 3,
        retrieval_hit_rate: 0.9,
        not_found_rate: 0.1,
        latency_ms_average: 500,
      }),
      profile("local_profile", {
        provider_type: "ollama",
        retrieval_hit_rate: 0.8,
        not_found_rate: 0.2,
        latency_ms_average: 900.1234,
        local_model_metrics: {
          invalid_json_rate: 0.05,
          timeout_rate: 0.01,
          fallback_frequency: null,
          estimated_compute_latency_ms: 120,
          tokens_per_second: 30,
        },
      }),
      profile("custom_x", {
        run_count: 0,
        local_model_metrics: {
          invalid_json_rate: 0.1,
          timeout_rate: null,
          fallback_frequency: null,
          estimated_compute_latency_ms: 80,
          tokens_per_second: 10,
        },
      }),
    ],
    release_gate_recommendations: [
      {
        provider_profile: "cloud_baseline",
        is_ready: true,
        failing_checks: [],
        passing_checks: ["hit"],
        recommendation: "Ship it",
      },
      {
        provider_profile: "local_profile",
        is_ready: false,
        failing_checks: ["faithfulness below 70%"],
        passing_checks: [],
        recommendation: "Hold back",
      },
    ],
    default_thresholds: { faithfulness: 0.7, latency: 2000 },
    generated_at: "2026-06-10T10:00:00Z",
    ...over,
  };
}

function renderPanel(props: { evaluationSetId?: string; canAdmin?: boolean }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ModelProfileComparisonPanel {...props} />
    </QueryClientProvider>,
  );
}

function rowFor(label: string) {
  return screen.getByText(label).closest("tr")!;
}

describe("ModelProfileComparisonPanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.getModelProfileComparisonReport.mockResolvedValue(report());
    api.listBenchmarkSuites.mockResolvedValue({ items: [], total: 0 });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders the metrics table, local metrics, gates and thresholds", async () => {
    renderPanel({});
    expect(await screen.findByText("Retrieval Hit Rate")).toBeInTheDocument();
    expect(api.getModelProfileComparisonReport).toHaveBeenCalledWith(null);
    expect(screen.getByText("(3 runs)")).toBeInTheDocument();
    expect(screen.getAllByText("(1 run)").length).toBe(1);
    expect(screen.queryByText("(0 run)")).toBeNull();

    expect(rowFor("Retrieval Hit Rate")).toHaveTextContent("90.0%80.0%—");
    // best (highest) hit rate highlighted, lowest not-found rate highlighted
    const hitCells = rowFor("Retrieval Hit Rate").querySelectorAll("td");
    expect(hitCells[1]).toHaveClass("text-green-700");
    expect(hitCells[2]).not.toHaveClass("text-green-700");
    const nfCells = rowFor("Not-Found Rate").querySelectorAll("td");
    expect(nfCells[1]).toHaveClass("text-green-700");
    expect(nfCells[2]).not.toHaveClass("text-green-700");
    expect(rowFor("Avg Latency (ms)")).toHaveTextContent("500.000900.123—");

    // Local metrics: only profiles that define them; lowest is best for rates
    expect(rowFor("Invalid JSON Rate")).toHaveTextContent("—5.0%10.0%");
    const tps = rowFor("Tokens / Second").querySelectorAll("td");
    expect(tps[2]).toHaveClass("text-green-700");
    expect(tps[2]).toHaveTextContent("30.000");
    expect(tps[1]).toHaveClass("text-gray-300");

    expect(screen.getByText("(openai)")).toBeInTheDocument();
    expect(screen.getByText("Release gate")).toBeInTheDocument();
    expect(screen.getByText("Ship it")).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("Not ready")).toBeInTheDocument();
    expect(screen.getByText("faithfulness below 70%")).toBeInTheDocument();
    expect(screen.getByText(/Thresholds:/)).toHaveTextContent(
      "faithfulness=70% · latency=2000",
    );
    expect(screen.getByText(/Report generated/)).toBeInTheDocument();
    // not admin: no benchmark section
    expect(api.listBenchmarkSuites).not.toHaveBeenCalled();
  });

  it("passes the evaluation set id to the report request", async () => {
    renderPanel({ evaluationSetId: "set-9" });
    await screen.findByText("Retrieval Hit Rate");
    expect(api.getModelProfileComparisonReport).toHaveBeenCalledWith("set-9");
  });

  it("shows the empty state when no profiles exist", async () => {
    api.getModelProfileComparisonReport.mockResolvedValue(
      report({ profiles: [] }),
    );
    renderPanel({});
    expect(
      await screen.findByText(/No completed evaluation runs/),
    ).toBeInTheDocument();
  });

  it("shows an error and retries", async () => {
    api.getModelProfileComparisonReport.mockRejectedValueOnce(new Error("x"));
    renderPanel({});
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Retrieval Hit Rate")).toBeInTheDocument();
  });

  it("refresh refetches the report", async () => {
    renderPanel({});
    await screen.findByText("Retrieval Hit Rate");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(api.getModelProfileComparisonReport).toHaveBeenCalledTimes(2),
    );
  });

  it("admins can trigger a benchmark run for the selected suite and profile", async () => {
    api.listBenchmarkSuites.mockResolvedValue({
      items: [
        {
          suite_id: "s1",
          name: "Suite one",
          description: "",
          quality_dimension: "json",
          case_count: 5,
        },
        {
          suite_id: "s2",
          name: "Suite two",
          description: "",
          quality_dimension: "x",
          case_count: 7,
        },
      ],
      total: 2,
    });
    api.triggerBenchmarkRun.mockResolvedValue({
      evaluation_run_id: "abcdef123456",
      suite_id: "s2",
      provider_profile: "cloud_baseline",
      status: "queued",
    });
    renderPanel({ canAdmin: true });
    expect(await screen.findByText("Run a benchmark suite")).toBeVisible();
    expect(screen.getByText("Suite two (7 cases)")).toBeInTheDocument();
    const [suiteSel, profileSel] = screen.getAllByRole("combobox");
    fireEvent.change(suiteSel, { target: { value: "s2" } });
    fireEvent.change(profileSel, { target: { value: "cloud_baseline" } });
    fireEvent.click(screen.getByRole("button", { name: "Run benchmark" }));
    expect(
      await screen.findByText("Run queued: abcdef12… (cloud_baseline)"),
    ).toBeInTheDocument();
    expect(api.triggerBenchmarkRun).toHaveBeenCalledWith("s2", {
      suite_id: "s2",
      provider_profile: "cloud_baseline",
    });
  });

  it("defaults to the first suite and local profile, and reports trigger errors", async () => {
    api.listBenchmarkSuites.mockResolvedValue({
      items: [
        {
          suite_id: "s1",
          name: "Suite one",
          description: "",
          quality_dimension: "json",
          case_count: 5,
        },
      ],
      total: 1,
    });
    api.triggerBenchmarkRun.mockRejectedValue(new Error("denied"));
    renderPanel({ canAdmin: true });
    fireEvent.click(
      await screen.findByRole("button", { name: "Run benchmark" }),
    );
    await waitFor(() =>
      expect(api.triggerBenchmarkRun).toHaveBeenCalledWith("s1", {
        suite_id: "s1",
        provider_profile: "local_profile",
      }),
    );
    expect(
      await screen.findByText(/denied|unexpected|went wrong|error/i, {
        selector: "p.text-xs",
      }),
    ).toBeInTheDocument();
  });

  it("shows suite loading errors and hides the section with no suites", async () => {
    api.listBenchmarkSuites.mockRejectedValue(new Error("suites down"));
    const { unmount } = renderPanel({ canAdmin: true });
    await screen.findByText("Retrieval Hit Rate");
    await waitFor(() =>
      expect(screen.queryByText("Run a benchmark suite")).toBeNull(),
    );
    expect(screen.queryByText("Loading benchmark suites…")).toBeNull();
    unmount();

    api.listBenchmarkSuites.mockResolvedValue({ items: [], total: 0 });
    renderPanel({ canAdmin: true });
    await screen.findByText("Retrieval Hit Rate");
    expect(screen.queryByText("Run a benchmark suite")).toBeNull();
  });

  it("refreshes the report a few seconds after a benchmark was triggered", async () => {
    api.listBenchmarkSuites.mockResolvedValue({
      items: [
        {
          suite_id: "s1",
          name: "Suite one",
          description: "",
          quality_dimension: "json",
          case_count: 5,
        },
      ],
      total: 1,
    });
    api.triggerBenchmarkRun.mockResolvedValue({
      evaluation_run_id: "abcdef123456",
      suite_id: "s1",
      provider_profile: "local_profile",
      status: "queued",
    });
    renderPanel({ canAdmin: true });
    const btn = await screen.findByRole("button", { name: "Run benchmark" });
    await screen.findByText("Retrieval Hit Rate");
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(btn);
    await screen.findByText(/Run queued/);
    const before = api.getModelProfileComparisonReport.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    await waitFor(() =>
      expect(api.getModelProfileComparisonReport.mock.calls.length).toBe(
        before + 1,
      ),
    );
  });
});
