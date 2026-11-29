import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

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

function experiment(id: string, status: string) {
  return {
    experiment_id: id,
    name: `Experiment ${id}`,
    description: null,
    evaluation_set_id: "abcdef1234567890",
    status,
    variants: [],
  };
}

const never = () => new Promise(() => undefined);

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  const items = [experiment("e1", "failed"), experiment("e2", "archived")];
  api.listAbExperiments.mockResolvedValue({ items });
  api.getAbExperiment.mockResolvedValue(items[0]);
  api.listExperimentRuns.mockResolvedValue({ items: [] });
});

describe("AbTestPanel status and pending states", () => {
  it("highlights failed experiments and shows unknown statuses neutrally", async () => {
    renderWithProviders(<AbTestPanel />);

    expect((await screen.findByText("FAILED")).className).toContain(
      "bg-red-100",
    );
    expect(screen.getByText("ARCHIVED").className).toContain("bg-gray-100");
  });

  it("locks the create button while the experiment is created", async () => {
    api.createAbExperiment.mockImplementation(never);
    renderWithProviders(<AbTestPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "+ New" }));
    fireEvent.change(screen.getByPlaceholderText(/Prompt v2 vs v3/), {
      target: { value: "Next" },
    });
    fireEvent.change(
      screen.getByPlaceholderText("UUID of evaluation dataset"),
      { target: { value: "set-1" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Create Experiment" }));

    expect(
      await screen.findByRole("button", { name: "Creating…" }),
    ).toBeDisabled();
  });

  it("locks the add-variant button while the variant is added", async () => {
    api.addVariant.mockImplementation(never);
    renderWithProviders(<AbTestPanel />);
    fireEvent.click(
      await screen.findByRole("button", { name: /Experiment e1/ }),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "+ Add variant" }),
    );
    fireEvent.change(screen.getByPlaceholderText(/e\.g\. Control/), {
      target: { value: "Candidate" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add Variant" }));

    expect(
      await screen.findByRole("button", { name: "Adding…" }),
    ).toBeDisabled();
    expect(api.addVariant).toHaveBeenCalledWith("e1", {
      label: "Candidate",
      rag_profile_id: null,
      rag_profile_version: null,
      model_profile_key: null,
      prompt_template_version_id: null,
    });
  });
});
