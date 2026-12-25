import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LEGACY_HISTORY_KEY } from "@/components/evaluations/evaluation-history-storage";
import { renderWithProviders } from "@/test/render";

import { useRunHistory } from "./use-run-history";

const api = vi.hoisted(() => ({ listRuns: vi.fn() }));

vi.mock("@/lib/api/evaluation-runs", () => api);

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
    window.localStorage.setItem(
      LEGACY_HISTORY_KEY,
      JSON.stringify([{ runId: "z", datasetId: "d", runName: "of someone" }]),
    );
  });

  it("shows the server rows only and drops the browser history", async () => {
    api.listRuns.mockResolvedValue({
      items: [
        serverRow("a", "set-1", "server a"),
        serverRow("c", "set-2222-2", "server c"),
      ],
    });
    renderWithProviders(<History />);
    expect(await screen.findByText("server a / Policies")).toBeInTheDocument();
    expect(screen.getByText("server c / Set set-2222")).toBeInTheDocument();
    expect(screen.queryByText(/of someone/)).not.toBeInTheDocument();
    expect(window.localStorage.getItem(LEGACY_HISTORY_KEY)).toBeNull();
  });
});
