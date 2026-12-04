import { describe, expect, it } from "vitest";

import {
  budgetKindOf,
  budgetStoppedWithoutAnswer,
  budgetView,
  formatTokens,
  formatUsd,
  outcomeView,
  progressRows,
  runProgressState,
} from "@/components/workspace/agent-run-progress";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

function run(over: Record<string, unknown> = {}): AgentRunDetailResponse {
  return {
    run_id: "r1",
    organization_id: "o1",
    status: "running",
    surface: "api",
    outcome: {},
    budget: {},
    costs: {},
    steps: [],
    tool_calls: [],
    approvals: [],
    created_at: "x",
    updated_at: "x",
    ...over,
  } as unknown as AgentRunDetailResponse;
}

describe("runProgressState", () => {
  it("prefers a pending approval, then a budget stop, then the status", () => {
    expect(runProgressState(run({ status: "waiting_approval" }))).toBe(
      "approval_pending",
    );
    expect(runProgressState(run({ approvals: [{ status: "pending" }] }))).toBe(
      "approval_pending",
    );
    expect(
      runProgressState(
        run({ status: "completed", outcome: { budget_reached: "tokens" } }),
      ),
    ).toBe("budget_reached");
    expect(runProgressState(run({ status: "failed" }))).toBe("failed");
    expect(runProgressState(run({ status: "cancelled" }))).toBe("cancelled");
    expect(runProgressState(run({ status: "completed" }))).toBe("completed");
    expect(runProgressState(run())).toBe("running");
    expect(
      runProgressState(run({ approvals: undefined, tool_calls: undefined })),
    ).toBe("running");
    expect(progressRows(run({ tool_calls: undefined }))).toEqual([]);
  });
});

describe("budgetKindOf", () => {
  it("maps known kinds, unknown kinds to other, and absence to null", () => {
    expect(budgetKindOf(run({ outcome: { budget_reached: "cost" } }))).toBe(
      "cost",
    );
    expect(budgetKindOf(run({ outcome: { budget_reached: "weird" } }))).toBe(
      "other",
    );
    expect(budgetKindOf(run({ outcome: { budget_reached: null } }))).toBeNull();
    expect(budgetKindOf(run({ outcome: undefined }))).toBeNull();
  });
});

describe("progressRows", () => {
  it("uses the usage ledger when present", () => {
    const rows = progressRows(
      run({
        usage: {
          entries: [
            { kind: "model", sequence: 1, name: "model", total_tokens: 5 },
            {
              kind: "tool",
              sequence: 1,
              name: "read_chunks",
              cache_hit: true,
              cost_usd: "0.5",
              cached_tokens: 2,
              stop_reason: "x",
              duration_ms: 4,
              outcome: "success",
            },
            { kind: "final", sequence: 2, name: "final_answer" },
            { kind: "other", sequence: 3, name: "t" },
            { kind: "tool", sequence: 4, name: "t", cost_usd: "bad" },
          ],
        },
      }),
    );
    expect(rows.map((r) => r.kind)).toEqual([
      "model",
      "tool",
      "final",
      "tool",
      "tool",
    ]);
    expect(rows[0].name).toBe("");
    expect(rows[1]).toMatchObject({
      name: "read_chunks",
      cacheHit: true,
      costUsd: 0.5,
      cachedTokens: 2,
      outcome: "success",
    });
    expect(rows[4].costUsd).toBe(0);
    expect(rows[2].outcome).toBeNull();
  });

  it("falls back to tool calls for plan runs", () => {
    const rows = progressRows(
      run({
        tool_calls: [
          { tool_call_id: "a", tool_name: "x", status: "succeeded" },
          {
            tool_call_id: "b",
            tool_name: "y",
            status: "failed",
            latency_ms: 9,
          },
        ],
      }),
    );
    expect(rows.map((r) => [r.name, r.outcome, r.durationMs])).toEqual([
      ["x", "success", 0],
      ["y", "failed", 9],
    ]);
  });
});

describe("budgetView and formatting", () => {
  it("reads limits and usage from the ledger, costs, or defaults", () => {
    expect(
      budgetView(
        run({
          usage: { totals: { total_tokens: 7 } },
          budget: { max_total_tokens: 100, max_total_cost_usd: "1.50" },
          total_cost_usd: "0.2",
        }),
      ),
    ).toEqual({
      tokensUsed: 7,
      tokensLimit: 100,
      costUsed: 0.2,
      costLimit: 1.5,
    });
    expect(
      budgetView(run({ costs: { total_tokens: 3, total_cost_usd: "0.4" } })),
    ).toEqual({
      tokensUsed: 3,
      tokensLimit: null,
      costUsed: 0.4,
      costLimit: null,
    });
    expect(
      budgetView(run({ costs: undefined, budget: undefined })),
    ).toMatchObject({ tokensUsed: 0, costUsed: 0 });
    expect(
      budgetView(run({ budget: { max_total_tokens: "abc" } })).tokensLimit,
    ).toBeNull();
  });

  it("formats tokens and dollars", () => {
    expect(formatTokens(12345)).toBe("12,345");
    expect(formatUsd(0.001)).toBe("<$0.01");
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(1.234)).toBe("$1.23");
  });
});

describe("budget failures", () => {
  const failed = (details: unknown) =>
    run({
      status: "failed",
      error_details: { code: "budget_exceeded", details },
    });

  it("reads the budget of a run that failed with budget_exceeded", () => {
    expect(budgetKindOf(failed({ budget: "tokens" }))).toBe("tokens");
    expect(budgetKindOf(failed({}))).toBe("other");
    expect(budgetKindOf(failed(undefined))).toBe("other");
    expect(runProgressState(failed({ budget: "cost" }))).toBe("budget_reached");
    expect(budgetStoppedWithoutAnswer(failed({ budget: "cost" }))).toBe(true);
  });

  it("ignores other failures and answered budget stops", () => {
    expect(
      budgetKindOf(run({ status: "failed", error_details: { code: "x" } })),
    ).toBeNull();
    expect(runProgressState(run({ status: "failed" }))).toBe("failed");
    expect(
      budgetStoppedWithoutAnswer(
        run({ status: "completed", outcome: { budget_reached: "steps" } }),
      ),
    ).toBe(false);
  });
});

describe("outcomeView", () => {
  it("only treats unknown codes as failures", () => {
    expect(outcomeView("success").tone).toBe("success");
    expect(outcomeView("approval_required").labelKey).toBe("approval");
    expect(outcomeView("queued").labelKey).toBe("running");
    expect(outcomeView("running").tone).toBe("neutral");
    expect(outcomeView("cancelled").labelKey).toBe("cancelled");
    expect(outcomeView("failed").tone).toBe("failed");
  });
});
