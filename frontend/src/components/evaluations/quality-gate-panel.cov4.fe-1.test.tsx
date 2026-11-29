import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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

describe("QualityGatePanel malformed list", () => {
  it("shows the empty state when the response has no items", async () => {
    api.listQualityGates.mockResolvedValue({});
    renderWithProviders(<QualityGatePanel />);

    expect(await screen.findByText("No quality gates")).toBeInTheDocument();
  });
});
