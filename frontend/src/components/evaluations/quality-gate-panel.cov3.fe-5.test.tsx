import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QualityGatePanel } from "@/components/evaluations/quality-gate-panel";
import { renderWithProviders } from "@/test/render";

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

function gate(id: string, name: string) {
  return {
    quality_gate_id: id,
    name,
    description: null,
    thresholds: { custom_metric: 0.5 },
    baseline_evaluation_run_id: null,
    baseline_safety_run_id: null,
    created_by_id: null,
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
  };
}

const RUN = {
  gate_run_id: "run-1",
  quality_gate_id: "gate-1",
  evaluation_run_id: "eval-1",
  safety_eval_run_id: null,
  verdict: "failed",
  passed_checks: [],
  failed_checks: [],
  override_reason: null,
  overridden_by_id: null,
  overridden_at: null,
  created_at: "2026-06-02T00:00:00Z",
  updated_at: "2026-06-02T00:00:00Z",
};

function list(items: unknown[]) {
  return { items, total: items.length, limit: 50, offset: 0 };
}

const never = () => new Promise(() => undefined);

async function selectGate(name: RegExp = /First gate/): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name }));
}

beforeEach(() => {
  vi.restoreAllMocks();
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listQualityGates.mockResolvedValue(
    list([gate("gate-1", "First gate"), gate("gate-2", "Second gate")]),
  );
  api.listQualityGateRuns.mockResolvedValue(list([RUN]));
  api.getQualityGateReport.mockResolvedValue({ gate_run_id: "run-1" });
});

describe("QualityGatePanel display fallbacks", () => {
  it("shows unknown verdicts and threshold keys as given", async () => {
    api.listQualityGateRuns.mockResolvedValue(
      list([{ ...RUN, verdict: "skipped" }]),
    );
    renderWithProviders(<QualityGatePanel />);
    await selectGate();

    expect(await screen.findByText("SKIPPED")).toBeInTheDocument();
    expect(screen.getByText(/custom metric/).closest("li")).toHaveTextContent(
      "custom metric: 50.0%",
    );
  });
});

describe("QualityGatePanel pending states", () => {
  it("locks the override button while it applies", async () => {
    api.overrideQualityGateRun.mockImplementation(never);
    renderWithProviders(<QualityGatePanel />);
    await selectGate();
    fireEvent.click(
      await screen.findByRole("button", { name: /Override gate/ }),
    );
    fireEvent.change(screen.getByPlaceholderText(/Provide a detailed reason/), {
      target: { value: "A sufficiently long reason" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply override" }));

    expect(
      await screen.findByRole("button", { name: "Applying…" }),
    ).toBeDisabled();
  });

  it("locks the run button while a gate run is triggered", async () => {
    api.triggerQualityGateRun.mockImplementation(never);
    renderWithProviders(<QualityGatePanel />);
    await selectGate();
    fireEvent.change(
      await screen.findByPlaceholderText("Evaluation run ID (UUID)"),
      { target: { value: "eval-9" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Run gate" }));

    expect(
      await screen.findByRole("button", { name: "Running…" }),
    ).toBeDisabled();
  });

  it("omits cleared thresholds and locks the button while creating", async () => {
    api.createQualityGate.mockImplementation(never);
    renderWithProviders(<QualityGatePanel />);
    fireEvent.click(await screen.findByRole("button", { name: "+ New gate" }));
    fireEvent.change(screen.getByPlaceholderText("Gate name"), {
      target: { value: "Strict" },
    });
    const [hitRate, citation] = screen.getAllByRole("spinbutton");
    fireEvent.change(hitRate!, { target: { value: "0.9" } });
    fireEvent.change(citation!, { target: { value: "0.5" } });
    fireEvent.change(citation!, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Create gate" }));

    expect(
      await screen.findByRole("button", { name: "Creating…" }),
    ).toBeDisabled();
    expect(api.createQualityGate).toHaveBeenCalledWith({
      name: "Strict",
      description: null,
      thresholds: { retrieval_hit_rate_min: 0.9 },
    });
  });

  it("keeps the newly selected gate when another one finishes deleting", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let resolve: () => void = () => undefined;
    api.deleteQualityGate.mockReturnValue(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<QualityGatePanel />);
    await selectGate();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() =>
      expect(api.deleteQualityGate).toHaveBeenCalledWith("gate-1"),
    );
    await selectGate(/Second gate/);
    resolve();

    await waitFor(() => expect(api.listQualityGates).toHaveBeenCalledTimes(2));
    expect(
      screen.getByRole("heading", { name: "Second gate" }),
    ).toBeInTheDocument();
  });

  it("does not cap the latency limit in milliseconds at 1", async () => {
    renderWithProviders(<QualityGatePanel />);
    fireEvent.click(await screen.findByRole("button", { name: "+ New gate" }));
    const latency = screen
      .getByText(/Latency p95 max/)
      .parentElement!.querySelector("input")!;

    expect(latency).not.toHaveAttribute("max");
    expect(
      screen
        .getByText(/Latency p95 max/)
        .closest("div.grid")!
        .querySelectorAll('input[max="1"]'),
    ).toHaveLength(6);
  });
});
