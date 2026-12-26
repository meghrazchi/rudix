import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EffectivePolicyPanel } from "@/components/admin/agent-policy/EffectivePolicyPanel";

const api = vi.hoisted(() => ({ getEffectivePolicyForRun: vi.fn() }));

vi.mock("@/lib/api/admin-agent-policy", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/admin-agent-policy")>();
  return { ...actual, getEffectivePolicyForRun: api.getEffectivePolicyForRun };
});

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <EffectivePolicyPanel runId="run-1" />
    </QueryClientProvider>,
  );
}

describe("EffectivePolicyPanel", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows loading then the resolved policy with budgets and tools", async () => {
    api.getEffectivePolicyForRun.mockResolvedValue({
      run_id: "run-1",
      organization_id: "org-1",
      snapshot_recorded_at: "2026-06-01T00:00:00Z",
      org_budget: {
        max_steps: 8,
        max_tool_calls_per_run: 20,
        max_total_tokens: null,
        max_total_cost_usd: 1.5,
      },
      resolved_tools: [
        {
          tool_name: "search_documents",
          enabled: true,
          approval_required: false,
          required_roles: ["admin", "member"],
          max_calls_per_run: 5,
        },
        {
          tool_name: "documents.delete",
          enabled: false,
          approval_required: true,
          required_roles: ["owner"],
          max_calls_per_run: 1,
        },
      ],
    });
    renderPanel();
    expect(screen.getByText("Loading policy…")).toBeInTheDocument();
    expect(
      await screen.findByText("Effective policy at run time"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Captured at/)).toBeInTheDocument();
    expect(screen.getByText("8")).toBeInTheDocument();
    expect(screen.getByText("1.5")).toBeInTheDocument();
    expect(screen.getByText("unlimited")).toBeInTheDocument();
    expect(screen.getByText("search_documents")).toBeInTheDocument();
    expect(screen.getByText("admin, member")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(api.getEffectivePolicyForRun).toHaveBeenCalledWith("run-1");
  });

  it("omits optional sections when budget, tools and timestamp are absent", async () => {
    api.getEffectivePolicyForRun.mockResolvedValue({
      run_id: "run-1",
      organization_id: "org-1",
      resolved_tools: [],
    });
    renderPanel();
    await screen.findByText("Effective policy at run time");
    expect(screen.queryByText("Org budget limits")).not.toBeInTheDocument();
    expect(screen.queryByText("Tool policies")).not.toBeInTheDocument();
    expect(screen.queryByText(/Captured at/)).not.toBeInTheDocument();
  });

  it("shows an error message when loading fails", async () => {
    api.getEffectivePolicyForRun.mockRejectedValue(new Error("nope"));
    renderPanel();
    expect(
      await screen.findByText(/\S/, { selector: ".text-app-danger" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Effective policy at run time"),
    ).not.toBeInTheDocument();
  });
});
