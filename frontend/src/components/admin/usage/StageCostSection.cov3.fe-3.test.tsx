import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { StageCostSection } from "@/components/admin/usage/StageCostSection";
import type { UsageStageCostsResponse } from "@/lib/api/admin-usage";

const getUsageStageCosts = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/admin-usage", async (importOriginal) => {
  const original =
    await importOriginal<typeof import("@/lib/api/admin-usage")>();
  return {
    ...original,
    getUsageStageCosts: (query: unknown) => getUsageStageCosts(query),
  };
});

vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: () => <div data-testid="stage-chart" />,
}));

function renderSection(enabled?: boolean) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <StageCostSection from="2026-11-01" to="2026-11-28" enabled={enabled} />
    </QueryClientProvider>,
  );
}

// Only cancelled answers, with the server-defaulted counters left out.
const sparse = {
  organization_id: "org-1",
  from_date: "2026-11-01",
  to_date: "2026-11-28",
  question_count: 0,
  cancelled_count: 3,
  stages: [{ stage: "generate", estimated: false }],
  plans: [{ plan_key: "other" }],
} as unknown as UsageStageCostsResponse;

beforeEach(() => {
  getUsageStageCosts.mockReset();
});

describe("StageCostSection edge cases", () => {
  it("retries after a failed request", async () => {
    getUsageStageCosts
      .mockRejectedValueOnce(new Error("usage offline"))
      .mockResolvedValue(sparse);
    renderSection();

    expect(await screen.findByText("usage offline")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));

    expect(
      await screen.findByText("Tokens and cost per stage"),
    ).toBeInTheDocument();
    expect(getUsageStageCosts).toHaveBeenCalledTimes(2);
  });

  it("shows zero counts for omitted counters and no unrecorded note", async () => {
    getUsageStageCosts.mockResolvedValue(sparse);
    renderSection();

    const stageTable = await screen.findByRole("table", {
      name: "Tokens and cost per stage",
    });
    const stageCells = within(stageTable).getAllByRole("cell");
    expect(stageCells[1]).toHaveTextContent(/^0$/);
    expect(stageCells[2]).toHaveTextContent(/^0$/);
    expect(stageCells[4]).toHaveTextContent(/^0$/);

    const planTable = screen.getByRole("table", {
      name: "Cost per question by plan",
    });
    expect(within(planTable).getAllByRole("cell")[1]).toHaveTextContent(/^0$/);
    expect(screen.queryByText(/answered before/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("stage-chart")).not.toBeInTheDocument();
  });

  it("does not request anything while disabled", () => {
    renderSection(false);
    expect(getUsageStageCosts).not.toHaveBeenCalled();
    expect(
      screen.getByText("No chat activity in this range"),
    ).toBeInTheDocument();
  });
});
