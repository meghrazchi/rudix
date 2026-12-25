import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";

import { useRunHistory } from "./use-run-history";

const api = vi.hoisted(() => ({ listRuns: vi.fn() }));
const storage = vi.hoisted(() => ({ readEvaluationRunHistory: vi.fn() }));

vi.mock("@/lib/api/evaluation-runs", () => api);
vi.mock("@/components/evaluations/evaluation-history-storage", () => storage);

const sets = [{ evaluation_set_id: "set-1", name: "Policies" }] as never;

function History() {
  return (
    <ul>
      {useRunHistory(sets).map((row) => (
        <li key={row.runId}>
          {row.runName} / {row.datasetName}
        </li>
      ))}
    </ul>
  );
}

const serverRow = (id: string, setId: string, name: string) => ({
  evaluation_run_id: id,
  evaluation_set_id: setId,
  run_name: name,
  status: "completed",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
});

describe("useRunHistory", () => {
  beforeEach(() => {
    storage.readEvaluationRunHistory.mockReturnValue([
      { runId: "a", runName: "browser a", datasetName: "Old" },
      { runId: "b", runName: "browser b", datasetName: "Old" },
    ]);
  });

  it("lets the server win over the browser rows", async () => {
    api.listRuns.mockResolvedValue({
      items: [
        serverRow("a", "set-1", "server a"),
        serverRow("c", "set-2222-2", "server c"),
      ],
    });
    renderWithProviders(<History />);
    expect(await screen.findByText("server a / Policies")).toBeInTheDocument();
    expect(screen.getByText("browser b / Old")).toBeInTheDocument();
    expect(screen.getByText("server c / Set set-2222")).toBeInTheDocument();
  });
});
