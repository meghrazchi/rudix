import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AbTestPanel } from "@/components/evaluations/ab-test-panel";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  addVariant: vi.fn(),
  approveVariant: vi.fn(),
  createAbExperiment: vi.fn(),
  deleteAbExperiment: vi.fn(),
  finalizeExperimentRun: vi.fn(),
  getAbExperiment: vi.fn(),
  listAbExperiments: vi.fn(),
  listExperimentRuns: vi.fn(),
  rejectVariant: vi.fn(),
  removeVariant: vi.fn(),
  startExperimentRun: vi.fn(),
}));

vi.mock("@/lib/api/ab-testing", () => api);

function variant(overrides: Record<string, unknown> = {}) {
  return {
    variant_id: "v1",
    experiment_id: "e1",
    label: "Control",
    description: null,
    rag_profile_id: null,
    rag_profile_version: null,
    prompt_template_version_id: null,
    model_profile_key: null,
    approval_status: "pending",
    ...overrides,
  };
}

function experiment(overrides: Record<string, unknown> = {}) {
  return {
    experiment_id: "e1",
    name: "Exp one",
    description: null,
    evaluation_set_id: "abcdef1234567890",
    status: "draft",
    variants: [variant()],
    ...overrides,
  };
}

function run(overrides: Record<string, unknown> = {}) {
  return {
    experiment_run_id: "run-1",
    experiment_id: "e1",
    status: "draft",
    variant_summaries: [],
    comparison_report: {},
    ...overrides,
  };
}

function setup(exp = experiment(), runs: unknown[] = []) {
  api.listAbExperiments.mockResolvedValue({ items: [exp] });
  api.getAbExperiment.mockResolvedValue(exp);
  api.listExperimentRuns.mockResolvedValue({ items: runs });
  return renderWithProviders(<AbTestPanel />);
}

async function openExperiment() {
  fireEvent.click(await screen.findByRole("button", { name: /Exp one/ }));
  await screen.findByText(/Variants \(/);
}

describe("AbTestPanel coverage", () => {
  beforeEach(() => {
    Object.values(api).forEach((fn) => fn.mockReset());
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("creates an experiment with trimmed values and selects it", async () => {
    setup();
    api.createAbExperiment.mockResolvedValue(experiment());
    fireEvent.click(await screen.findByRole("button", { name: "+ New" }));
    const form = screen.getByText("New A/B Experiment").closest("form")!;
    const [nameInput, setInput] = within(form).getAllByRole("textbox") as [
      HTMLInputElement,
      HTMLInputElement,
    ];
    // whitespace-only submission is ignored
    fireEvent.change(nameInput, { target: { value: "   " } });
    fireEvent.submit(form);
    expect(api.createAbExperiment).not.toHaveBeenCalled();

    fireEvent.change(nameInput, { target: { value: "  New exp " } });
    const boxes = within(form).getAllByRole("textbox");
    fireEvent.change(boxes[1], { target: { value: "  some desc " } });
    fireEvent.change(boxes[2], { target: { value: " set-9 " } });
    expect(setInput).toBeDefined();
    fireEvent.click(
      within(form).getByRole("button", { name: "Create Experiment" }),
    );
    await waitFor(() =>
      expect(api.createAbExperiment.mock.calls[0][0]).toEqual({
        name: "New exp",
        description: "some desc",
        evaluation_set_id: "set-9",
      }),
    );
    await screen.findByText(/Variants \(/);
    expect(screen.queryByText("New A/B Experiment")).not.toBeInTheDocument();
  });

  it("sends a null description when blank", async () => {
    setup();
    api.createAbExperiment.mockResolvedValue(experiment());
    fireEvent.click(await screen.findByRole("button", { name: "+ New" }));
    const boxes = screen.getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "N" } });
    fireEvent.change(boxes[2], { target: { value: "S" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Experiment" }));
    await waitFor(() =>
      expect(api.createAbExperiment.mock.calls[0][0]).toEqual({
        name: "N",
        description: null,
        evaluation_set_id: "S",
      }),
    );
  });

  it("shows the API error on create failure and clears it on cancel", async () => {
    setup();
    api.createAbExperiment.mockRejectedValue(new Error("Dataset not found"));
    fireEvent.click(await screen.findByRole("button", { name: "+ New" }));
    const boxes = screen.getAllByRole("textbox");
    fireEvent.change(boxes[0], { target: { value: "N" } });
    fireEvent.change(boxes[2], { target: { value: "S" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Experiment" }));
    expect(await screen.findByText("Dataset not found")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Dataset not found")).not.toBeInTheDocument();
    expect(screen.queryByText("New A/B Experiment")).not.toBeInTheDocument();
  });

  it("deletes the selected experiment only after confirmation", async () => {
    setup();
    api.deleteAbExperiment.mockResolvedValue(undefined);
    await openExperiment();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(screen.getByRole("button", { name: "Delete experiment" }));
    expect(confirmSpy).toHaveBeenCalledWith(
      "Delete this experiment and all its data?",
    );
    expect(api.deleteAbExperiment).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Delete experiment" }));
    await waitFor(() =>
      expect(api.deleteAbExperiment.mock.calls[0][0]).toBe("e1"),
    );
    expect(
      await screen.findByText("Select an experiment to view details."),
    ).toBeInTheDocument();
  });

  it("shows loading in the sidebar and detail while queries are pending", async () => {
    api.listAbExperiments.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<AbTestPanel />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("shows empty list and disables run for experiments without variants", async () => {
    setup(experiment({ variants: [], description: "About it" }));
    await openExperiment();
    expect(screen.getByText("About it")).toBeInTheDocument();
    expect(
      screen.getByText("No variants yet — add at least two to compare."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Run Experiment" }),
    ).toBeDisabled();
    expect(screen.getByText("0 variants")).toBeInTheDocument();
  });

  it("starts a run and disables the button while the experiment is running", async () => {
    setup(experiment({ status: "running" }));
    await openExperiment();
    expect(
      screen.getByRole("button", { name: "Run Experiment" }),
    ).toBeDisabled();
  });

  it("runs an experiment and shows the starting state", async () => {
    setup();
    api.startExperimentRun.mockReturnValue(new Promise(() => {}));
    await openExperiment();
    fireEvent.click(screen.getByRole("button", { name: "Run Experiment" }));
    expect(
      await screen.findByRole("button", { name: "Starting…" }),
    ).toBeDisabled();
    expect(api.startExperimentRun.mock.calls[0][0]).toBe("e1");
  });

  it("approves, rejects and removes variants (with confirm)", async () => {
    setup(
      experiment({
        variants: [
          variant({
            description: "desc",
            rag_profile_id: "rag",
            rag_profile_version: null,
            model_profile_key: "m1",
            prompt_template_version_id: "0123456789abcdef",
          }),
          variant({
            variant_id: "v2",
            label: "Other",
            approval_status: "approved",
          }),
          variant({
            variant_id: "v3",
            label: "Bad",
            approval_status: "rejected",
          }),
        ],
      }),
    );
    api.approveVariant.mockResolvedValue({});
    api.rejectVariant.mockResolvedValue({});
    api.removeVariant.mockResolvedValue({});
    await openExperiment();
    expect(screen.getByText("RAG profile v?")).toBeInTheDocument();
    expect(screen.getByText("Model: m1")).toBeInTheDocument();
    expect(screen.getByText("Prompt version: 01234567")).toBeInTheDocument();
    expect(screen.getByText("APPROVED")).toBeInTheDocument();
    expect(screen.getByText("REJECTED")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() =>
      expect(api.approveVariant).toHaveBeenCalledWith("e1", "v1", {
        set_as_default_profile: false,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() =>
      expect(api.rejectVariant.mock.calls[0].slice(0, 2)).toEqual(["e1", "v1"]),
    );

    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const removeButtons = screen.getAllByRole("button", { name: "Remove" });
    fireEvent.click(removeButtons[0]);
    expect(confirmSpy).toHaveBeenCalledWith('Remove variant "Control"?');
    expect(api.removeVariant).not.toHaveBeenCalled();
    confirmSpy.mockReturnValue(true);
    fireEvent.click(removeButtons[0]);
    await waitFor(() =>
      expect(api.removeVariant.mock.calls[0].slice(0, 2)).toEqual(["e1", "v1"]),
    );
  });

  it("adds a variant with parsed version and handles errors and cancel", async () => {
    setup();
    api.addVariant.mockRejectedValueOnce(new Error("Bad variant"));
    api.addVariant.mockResolvedValueOnce({});
    await openExperiment();
    fireEvent.click(screen.getByRole("button", { name: "+ Add variant" }));
    const form = screen
      .getByRole("heading", { name: "Add Variant" })
      .closest("form")!;
    const inputs = within(form).getAllByRole("textbox");
    const version = within(form).getByRole("spinbutton");

    fireEvent.change(inputs[0], { target: { value: "  " } });
    fireEvent.submit(form);
    expect(api.addVariant).not.toHaveBeenCalled();

    fireEvent.change(inputs[0], { target: { value: " Challenger " } });
    fireEvent.change(inputs[1], { target: { value: " rag-9 " } });
    fireEvent.change(version, { target: { value: "4" } });
    fireEvent.change(inputs[2], { target: { value: "cloud" } });
    fireEvent.change(inputs[3], { target: { value: " ptv " } });
    fireEvent.submit(form);
    expect(await screen.findByText("Bad variant")).toBeInTheDocument();
    expect(api.addVariant.mock.calls[0]).toEqual([
      "e1",
      {
        label: "Challenger",
        rag_profile_id: "rag-9",
        rag_profile_version: 4,
        model_profile_key: "cloud",
        prompt_template_version_id: "ptv",
      },
    ]);

    fireEvent.change(version, { target: { value: "" } });
    fireEvent.change(inputs[1], { target: { value: "" } });
    fireEvent.change(inputs[2], { target: { value: "" } });
    fireEvent.change(inputs[3], { target: { value: "" } });
    fireEvent.submit(form);
    await waitFor(() => expect(api.addVariant).toHaveBeenCalledTimes(2));
    expect(api.addVariant.mock.calls[1][1]).toEqual({
      label: "Challenger",
      rag_profile_id: null,
      rag_profile_version: null,
      model_profile_key: null,
      prompt_template_version_id: null,
    });
    await waitFor(() =>
      expect(screen.queryByText("Add Variant", { selector: "h4" })).toBeNull(),
    );

    fireEvent.click(screen.getByRole("button", { name: "+ Add variant" }));
    const cancels = screen.getAllByRole("button", { name: "Cancel" });
    fireEvent.click(cancels[cancels.length - 1]);
    expect(screen.queryByText("Add Variant", { selector: "h4" })).toBeNull();
  });

  it("finalizes a running run and shows the in-progress hint", async () => {
    setup(experiment(), [run({ status: "running" })]);
    api.finalizeExperimentRun.mockReturnValue(new Promise(() => {}));
    await openExperiment();
    expect(
      await screen.findByText(/Variant evaluation runs in progress/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Finalize & compare" }));
    expect(
      await screen.findByRole("button", { name: "Finalizing…" }),
    ).toBeDisabled();
    expect(api.finalizeExperimentRun.mock.calls[0].slice(0, 2)).toEqual([
      "e1",
      "run-1",
    ]);
  });

  it("shows no-comparison text for non-completed or empty runs", async () => {
    setup(experiment(), [run({ status: "completed", variant_summaries: [] })]);
    await openExperiment();
    expect(
      await screen.findByText("No comparison data available."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Finalize & compare" }),
    ).not.toBeInTheDocument();
  });

  it("renders default metric rows, formatted values and ignores non-string winners", async () => {
    const summaries = [
      {
        variant_id: "v1",
        variant_label: "Control",
        status: "mystery",
        metrics_summary: {
          faithfulness_score: 0.5,
          latency_ms_p95: 480.4,
        },
        deltas_vs_reference: [],
      },
      {
        variant_id: "v2",
        variant_label: "Challenger",
        status: "completed",
        metrics_summary: { faithfulness_score: 0.75 },
        deltas_vs_reference: [],
      },
    ];
    setup(experiment(), [
      run({
        status: "completed",
        variant_summaries: summaries,
        comparison_report: { winner_by_metric: { a: 1 } },
      }),
    ]);
    await openExperiment();
    expect(await screen.findByText("Latency p95 (ms)")).toBeInTheDocument();
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    expect(screen.getByText("75.0%")).toBeInTheDocument();
    expect(screen.getByText("480 ms")).toBeInTheDocument();
    expect(screen.getByText("MYSTERY")).toBeInTheDocument();
    expect(screen.getAllByText("(ref)")).toHaveLength(4);
    expect(screen.queryByText(/Winners by metric/)).not.toBeInTheDocument();
  });

  it("renders delta rows with improved, regressed, unknown and cost values", async () => {
    const delta = (
      metric: string,
      d: number | null,
      improved: boolean | null,
    ) => ({
      metric,
      label: metric,
      reference_value: 0,
      variant_value: 0,
      delta: d,
      improved,
    });
    const summaries = [
      {
        variant_id: "v1",
        variant_label: "Control",
        status: "completed",
        metrics_summary: { cost_usd: 0.5, other: null, lat_ms: null },
        deltas_vs_reference: [delta("cost_usd", 0, null)],
      },
      {
        variant_id: "v2",
        variant_label: "Challenger",
        status: "completed",
        metrics_summary: { cost_usd: 0.25, other: 0.5, lat_ms: null },
        deltas_vs_reference: [
          delta("cost_usd", 0.1234, true),
          delta("other", -0.05, false),
          delta("lat_ms", null, null),
        ],
      },
    ];
    // metrics come from the first summary's deltas, so give it all three
    summaries[0].deltas_vs_reference = [
      delta("cost_usd", 0, null),
      delta("other", 0, null),
      delta("lat_ms", 0, null),
    ];
    setup(experiment(), [
      run({
        status: "completed",
        variant_summaries: summaries,
        comparison_report: { winner_by_metric: { cost_usd: "Challenger" } },
      }),
    ]);
    await openExperiment();
    expect(await screen.findByText("$0.5000")).toBeInTheDocument();
    expect(screen.getByText("$0.2500")).toBeInTheDocument();
    expect(screen.getByText("(+12.34%)")).toHaveClass("text-green-700");
    expect(screen.getByText("(-5.00%)")).toHaveClass("text-red-700");
    expect(screen.getByText("(—)")).toHaveClass("text-gray-400");
    expect(screen.getByText(/Winners by metric:/)).toBeInTheDocument();
    expect(screen.getByText(/cost_usd: Challenger/)).toBeInTheDocument();
  });

  it("refetches runs after start and after finalize succeed", async () => {
    setup(experiment(), [run({ status: "running" })]);
    api.startExperimentRun.mockResolvedValue({});
    api.finalizeExperimentRun.mockResolvedValue({});
    await openExperiment();
    await screen.findByRole("button", { name: "Finalize & compare" });
    const before = api.listExperimentRuns.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Run Experiment" }));
    await waitFor(() =>
      expect(api.listExperimentRuns.mock.calls.length).toBeGreaterThan(before),
    );
    const mid = api.listExperimentRuns.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Finalize & compare" }));
    await waitFor(() =>
      expect(api.listExperimentRuns.mock.calls.length).toBeGreaterThan(mid),
    );
  });
});
