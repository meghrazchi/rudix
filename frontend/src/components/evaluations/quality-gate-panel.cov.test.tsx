import { beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { QualityGatePanel } from "@/components/evaluations/quality-gate-panel";

const api = vi.hoisted(() => ({
  createQualityGate: vi.fn(),
  deleteQualityGate: vi.fn(),
  getQualityGateReport: vi.fn(),
  listQualityGateRuns: vi.fn(),
  listQualityGates: vi.fn(),
  overrideQualityGateRun: vi.fn(),
  triggerQualityGateRun: vi.fn(),
}));

vi.mock("@/lib/api/quality-gates", () => api);

const GATE = {
  quality_gate_id: "gate-1",
  name: "Release gate",
  description: "Blocks bad releases",
  thresholds: {
    retrieval_hit_rate_min: 0.8,
    latency_ms_p95_max: 1500.4,
    cost_usd_per_question_max: 0.0123,
    faithfulness_score_min: null,
  },
  baseline_evaluation_run_id: null,
  baseline_safety_run_id: null,
  created_by_id: null,
  created_at: "2026-06-01T00:00:00Z",
  updated_at: "2026-06-01T00:00:00Z",
};

const FAILED_RUN = {
  gate_run_id: "run-1",
  quality_gate_id: "gate-1",
  evaluation_run_id: "eval-1",
  safety_eval_run_id: null,
  verdict: "failed",
  passed_checks: [
    {
      metric: "retrieval_hit_rate_min",
      label: "Hit rate",
      threshold: 0.8,
      actual: 0.9,
      passed: true,
      detail: null,
    },
  ],
  failed_checks: [
    {
      metric: "latency_ms_p95_max",
      label: "Latency",
      threshold: 1500,
      actual: 2000.2,
      passed: false,
      detail: "too slow",
    },
    {
      metric: "cost_usd_per_question_max",
      label: "Cost",
      threshold: 0.01,
      actual: null,
      passed: false,
      detail: null,
    },
    {
      metric: "other",
      label: "Other",
      threshold: 3,
      actual: 4.567,
      passed: false,
      detail: null,
    },
  ],
  override_reason: null,
  overridden_by_id: null,
  overridden_at: null,
  created_at: "2026-06-02T00:00:00Z",
  updated_at: "2026-06-02T00:00:00Z",
};

const SELECT_HINT = "Select a quality gate to view details and run history.";

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <QualityGatePanel />
    </QueryClientProvider>,
  );
}

function list(items: unknown[]) {
  return { items, total: items.length, limit: 50, offset: 0 };
}

async function selectGate() {
  fireEvent.click(await screen.findByRole("button", { name: /Release gate/ }));
}

describe("QualityGatePanel", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.listQualityGates.mockResolvedValue(list([GATE]));
    api.listQualityGateRuns.mockResolvedValue(list([FAILED_RUN]));
    api.getQualityGateReport.mockResolvedValue({ gate_run_id: "run-1" });
  });

  it("shows empty state when no gates exist", async () => {
    api.listQualityGates.mockResolvedValue(list([]));
    renderPanel();
    expect(await screen.findByText("No quality gates")).toBeInTheDocument();
  });

  it("shows an error state when listing fails", async () => {
    api.listQualityGates.mockRejectedValueOnce(new Error("boom"));
    renderPanel();
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/Release gate/)).toBeInTheDocument();
    expect(api.listQualityGates).toHaveBeenCalledTimes(2);
  });

  it("renders thresholds, runs, checks and report link for a selected gate", async () => {
    renderPanel();
    expect(await screen.findByText(SELECT_HINT)).toBeInTheDocument();
    await selectGate();

    expect(await screen.findByText("Configured thresholds")).toBeVisible();
    expect(
      screen.getByText(/^Retrieval hit rate min:/).closest("li"),
    ).toHaveTextContent("Retrieval hit rate min: 80.0%");
    expect(
      screen.getByText(/^Latency p95 max \(ms\):/).closest("li"),
    ).toHaveTextContent("Latency p95 max (ms): 1500 ms");
    expect(
      screen.getByText(/^Cost per question max \(USD\):/).closest("li"),
    ).toHaveTextContent("$0.0123");
    expect(screen.queryByText(/faithfulness score min/)).toBeNull();

    expect(await screen.findByText("FAILED")).toBeInTheDocument();
    expect(screen.getByText("3 failed")).toBeInTheDocument();
    expect(
      screen.getByText(/actual 2000 ms \/ threshold 1500 ms/),
    ).toBeInTheDocument();
    expect(screen.getByText(/— too slow/)).toBeInTheDocument();
    expect(
      screen.getByText(/actual — \/ threshold \$0\.0100/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/actual 4\.57 \/ threshold 3\.00/),
    ).toBeInTheDocument();
    const link = await screen.findByRole("link", {
      name: "Download CI report JSON",
    });
    expect(link).toHaveAttribute(
      "href",
      "/api/v1/quality-gates/runs/run-1/report/download",
    );
    fireEvent.click(screen.getByRole("button", { name: /Release gate/ }));
    expect(screen.getByText(SELECT_HINT)).toBeInTheDocument();
  });

  it("renders a run without any recorded checks", async () => {
    api.listQualityGateRuns.mockResolvedValue(
      list([{ ...FAILED_RUN, passed_checks: [], failed_checks: [] }]),
    );
    renderPanel();
    await selectGate();
    expect(
      await screen.findByRole("button", { name: /Override gate/ }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Hit rate/)).not.toBeInTheDocument();
    expect(screen.queryByText(/too slow/)).not.toBeInTheDocument();
  });

  it("shows empty run history", async () => {
    api.listQualityGateRuns.mockResolvedValue(list([]));
    renderPanel();
    await selectGate();
    expect(await screen.findByText("No runs yet")).toBeInTheDocument();
  });

  it("renders passed and overridden verdicts without override controls", async () => {
    api.listQualityGateRuns.mockResolvedValue(
      list([
        {
          ...FAILED_RUN,
          gate_run_id: "r2",
          verdict: "passed",
          failed_checks: [],
        },
        {
          ...FAILED_RUN,
          gate_run_id: "r3",
          verdict: "overridden",
          override_reason: "Approved by lead",
        },
      ]),
    );
    renderPanel();
    await selectGate();
    expect(await screen.findByText("PASSED")).toBeInTheDocument();
    expect(screen.getByText("OVERRIDDEN")).toBeInTheDocument();
    expect(screen.getByText("Override: Approved by lead")).toBeInTheDocument();
    expect(screen.queryByText(/Override gate/)).toBeNull();
    expect(api.getQualityGateReport).not.toHaveBeenCalled();
  });

  it("triggers a run only when a run id is entered", async () => {
    api.triggerQualityGateRun.mockResolvedValue(FAILED_RUN);
    renderPanel();
    await selectGate();
    const runBtn = await screen.findByRole("button", { name: "Run gate" });
    expect(runBtn).toBeDisabled();
    fireEvent.change(screen.getByPlaceholderText("Evaluation run ID (UUID)"), {
      target: { value: "eval-9" },
    });
    expect(runBtn).toBeEnabled();
    fireEvent.click(runBtn);
    await waitFor(() =>
      expect(api.triggerQualityGateRun).toHaveBeenCalledWith("gate-1", {
        evaluation_run_id: "eval-9",
        safety_eval_run_id: null,
      }),
    );
    expect(
      await screen.findByText("Gate run completed — see results below."),
    ).toBeInTheDocument();
  });

  it("shows an error when triggering fails", async () => {
    api.triggerQualityGateRun.mockRejectedValue(new Error("nope"));
    renderPanel();
    await selectGate();
    fireEvent.change(await screen.findByPlaceholderText(/Safety eval run ID/), {
      target: { value: "s-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run gate" }));
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    expect(api.triggerQualityGateRun).toHaveBeenCalledWith("gate-1", {
      evaluation_run_id: null,
      safety_eval_run_id: "s-1",
    });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(api.triggerQualityGateRun).toHaveBeenCalledTimes(2),
    );
  });

  it("requires a 10 character reason before overriding, then submits", async () => {
    api.overrideQualityGateRun.mockResolvedValue({
      ...FAILED_RUN,
      verdict: "overridden",
    });
    renderPanel();
    await selectGate();
    fireEvent.click(
      await screen.findByRole("button", { name: /Override gate/ }),
    );
    const apply = screen.getByRole("button", { name: "Apply override" });
    expect(apply).toBeDisabled();
    const ta = screen.getByPlaceholderText(/Provide a detailed reason/);
    fireEvent.change(ta, { target: { value: "short" } });
    expect(apply).toBeDisabled();
    fireEvent.change(ta, { target: { value: "A sufficiently long reason" } });
    fireEvent.click(apply);
    await waitFor(() =>
      expect(api.overrideQualityGateRun).toHaveBeenCalledWith("run-1", {
        reason: "A sufficiently long reason",
      }),
    );
    await waitFor(() =>
      expect(
        screen.queryByPlaceholderText(/Provide a detailed reason/),
      ).toBeNull(),
    );
  });

  it("cancels the override form and shows override errors", async () => {
    api.overrideQualityGateRun.mockRejectedValue(new Error("denied"));
    renderPanel();
    await selectGate();
    fireEvent.click(
      await screen.findByRole("button", { name: /Override gate/ }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByPlaceholderText(/Provide a detailed reason/),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Override gate/ }));
    fireEvent.change(screen.getByPlaceholderText(/Provide a detailed reason/), {
      target: { value: "long enough reason" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply override" }));
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(api.overrideQualityGateRun).toHaveBeenCalledTimes(2),
    );
  });

  it("creates a gate with parsed thresholds and clears the form", async () => {
    api.createQualityGate.mockResolvedValue(GATE);
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "+ New gate" }));
    const create = screen.getByRole("button", { name: "Create gate" });
    expect(create).toBeDisabled();
    fireEvent.change(screen.getByPlaceholderText("Gate name"), {
      target: { value: "New gate" },
    });
    fireEvent.change(screen.getByPlaceholderText("Description (optional)"), {
      target: { value: "desc" },
    });
    const inputs = screen.getAllByPlaceholderText("leave blank to skip");
    expect(inputs).toHaveLength(8);
    fireEvent.change(inputs[0], { target: { value: "0.75" } });
    fireEvent.change(inputs[6], { target: { value: "1200" } });
    fireEvent.click(create);
    await waitFor(() =>
      expect(api.createQualityGate).toHaveBeenCalledWith({
        name: "New gate",
        description: "desc",
        thresholds: {
          retrieval_hit_rate_min: 0.75,
          latency_ms_p95_max: 1200,
        },
      }),
    );
    await waitFor(() =>
      expect(screen.queryByPlaceholderText("Gate name")).toBeNull(),
    );
  });

  it("sends null description and surfaces create errors", async () => {
    api.createQualityGate.mockRejectedValue(new Error("bad"));
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "+ New gate" }));
    fireEvent.change(screen.getByPlaceholderText("Gate name"), {
      target: { value: "G" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create gate" }));
    expect(await screen.findByText("Unable to load")).toBeInTheDocument();
    expect(api.createQualityGate).toHaveBeenCalledWith({
      name: "G",
      description: null,
      thresholds: {},
    });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByPlaceholderText("Gate name")).toBeNull();
  });

  it("deletes the selected gate only after confirmation", async () => {
    api.deleteQualityGate.mockResolvedValue(undefined);
    const confirm = vi.spyOn(window, "confirm");
    renderPanel();
    await selectGate();
    const del = await screen.findByRole("button", { name: "Delete" });
    confirm.mockReturnValueOnce(false);
    fireEvent.click(del);
    expect(api.deleteQualityGate).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    fireEvent.click(del);
    await waitFor(() =>
      expect(api.deleteQualityGate).toHaveBeenCalledWith("gate-1"),
    );
    await waitFor(() =>
      expect(screen.getByText(SELECT_HINT)).toBeInTheDocument(),
    );
    confirm.mockRestore();
  });
});
