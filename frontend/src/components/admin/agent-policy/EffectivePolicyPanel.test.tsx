import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EffectivePolicyPanel } from "@/components/admin/agent-policy/EffectivePolicyPanel";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ getEffectivePolicyForRun: vi.fn() }));
vi.mock("@/lib/api/admin-agent-policy", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/admin-agent-policy")>()),
  getEffectivePolicyForRun: api.getEffectivePolicyForRun,
}));

const TOOLS = [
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
];

describe("EffectivePolicyPanel", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lists each tool in words and says that the rules are today's", async () => {
    api.getEffectivePolicyForRun.mockResolvedValue({ resolved_tools: TOOLS });
    renderWithProviders(<EffectivePolicyPanel runId="run-1" />);
    const table = await screen.findByRole("table", { name: "Tools of agents" });
    const cells = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((row) =>
        within(row)
          .getAllByRole("cell")
          .map((cell) => cell.textContent),
      );
    expect(cells).toEqual([
      ["search_documents", "On", "No", "Admin, Member", "5"],
      ["documents.delete", "Off", "Yes", "Owner", "1"],
    ]);
    expect(screen.getByText(/These rules apply now/)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Columns" }),
    ).not.toBeInTheDocument();
    expect(api.getEffectivePolicyForRun).toHaveBeenCalledWith("run-1");
  });

  it("shows an error and loads again on request", async () => {
    api.getEffectivePolicyForRun
      .mockRejectedValueOnce(new Error("nope"))
      .mockResolvedValue({ resolved_tools: [] });
    renderWithProviders(<EffectivePolicyPanel runId="run-1" />);
    await userEvent.click(
      await screen.findByRole("button", { name: /try again|retry/i }),
    );
    expect(await screen.findByText("No tools")).toBeInTheDocument();
  });
});
