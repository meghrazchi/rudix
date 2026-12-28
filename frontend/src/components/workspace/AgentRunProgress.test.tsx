import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AgentRunProgress } from "@/components/workspace/AgentRunProgress";
import type { AgentRunDetailResponse } from "@/lib/api/agent";

function run(over: Record<string, unknown> = {}): AgentRunDetailResponse {
  return {
    run_id: "r1",
    organization_id: "o1",
    status: "completed",
    surface: "api",
    outcome: {},
    budget: { max_total_tokens: 200000, max_total_cost_usd: "1.00" },
    costs: {},
    total_cost_usd: "0.25",
    steps: [],
    tool_calls: [],
    approvals: [],
    usage: {
      entries: [
        {
          kind: "model",
          sequence: 1,
          name: "model",
          total_tokens: 1000,
          cached_tokens: 400,
          outcome: "success",
        },
        {
          kind: "tool",
          sequence: 1,
          name: "search_documents",
          outcome: "success",
          cache_hit: true,
        },
        {
          kind: "tool",
          sequence: 2,
          name: "custom_tool",
          outcome: "permission_denied",
        },
        {
          kind: "final",
          sequence: 2,
          name: "final_answer",
          outcome: "success",
        },
      ],
      totals: { total_tokens: 1000, cached_tokens: 400, cache_hits: 1 },
      truncated: true,
    },
    created_at: "x",
    updated_at: "x",
    ...over,
  } as unknown as AgentRunDetailResponse;
}

describe("AgentRunProgress", () => {
  it("renders steps, outcomes, cache hits, tokens, and cost", () => {
    render(<AgentRunProgress run={run()} />);
    expect(screen.getByText("Chose the next action")).toBeInTheDocument();
    expect(screen.getByText("Searched the documents")).toBeInTheDocument();
    expect(screen.getByText("Used custom_tool")).toBeInTheDocument();
    expect(screen.getByText("Wrote the grounded answer")).toBeInTheDocument();
    expect(screen.getByText("Cached result")).toBeInTheDocument();
    expect(screen.getByText("Failed (permission_denied)")).toBeInTheDocument();
    expect(screen.getByText("1,000 of 200,000")).toBeInTheDocument();
    expect(screen.getByText("$0.25 of $1.00")).toBeInTheDocument();
    expect(screen.getByText("1,000 tokens (400 cached)")).toBeInTheDocument();
    expect(
      screen.getByText("Showing the first steps only."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("agent-progress-approval")).toBeNull();
  });

  it("shows the budget stop state", () => {
    render(
      <AgentRunProgress
        run={run({ outcome: { budget_reached: "tokens" } })}
        compact
      />,
    );
    expect(screen.getByTestId("agent-progress-budget")).toHaveTextContent(
      "The task stopped at its limit: token budget",
    );
  });

  it("shows the budget state of a run that failed without an answer", () => {
    render(
      <AgentRunProgress
        run={run({
          status: "failed",
          error_details: {
            code: "budget_exceeded",
            details: { budget: "cost" },
          },
        })}
      />,
    );
    const banner = screen.getByTestId("agent-progress-budget");
    expect(banner).toHaveTextContent("The task stopped at its limit");
    expect(banner).toHaveTextContent("It stopped before it could give");
  });

  it("lists the steps in the compact view of the chat too", () => {
    render(
      <AgentRunProgress
        run={run({
          usage: { entries: [{ kind: "model", sequence: 1, name: "model" }] },
        })}
        compact
      />,
    );
    const step = screen.getByText("Chose the next action");
    // a step without an outcome yet shows none
    expect(step.parentElement).toHaveTextContent(/^Chose the next action$/);
  });

  it("shows the approval pending state", () => {
    render(<AgentRunProgress run={run({ status: "waiting_approval" })} />);
    expect(screen.getByTestId("agent-progress-approval")).toHaveTextContent(
      "Waiting for approval",
    );
  });

  it("shows an empty state and unlimited totals without a ledger", () => {
    render(
      <AgentRunProgress
        run={run({ usage: null, budget: {}, total_cost_usd: null })}
      />,
    );
    expect(screen.getByText("No steps yet.")).toBeInTheDocument();
    expect(screen.queryByText(/ of /)).toBeNull();
  });

  it("does not show non-failure outcomes as failures", () => {
    render(
      <AgentRunProgress
        run={run({
          usage: null,
          tool_calls: [
            { tool_call_id: "a", tool_name: "x", status: "running" },
            { tool_call_id: "b", tool_name: "y", status: "queued" },
            { tool_call_id: "c", tool_name: "z", status: "cancelled" },
          ],
        })}
      />,
    );
    expect(screen.getAllByText("In progress")).toHaveLength(2);
    expect(screen.getByText("Cancelled")).toBeInTheDocument();
    expect(screen.queryByText(/Failed/)).toBeNull();
  });

  it("shows an approval_required ledger entry as waiting", () => {
    render(
      <AgentRunProgress
        run={run({
          usage: {
            entries: [
              {
                kind: "tool",
                sequence: 1,
                name: "compare_documents",
                outcome: "approval_required",
              },
            ],
          },
        })}
      />,
    );
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.queryByText(/Failed/)).toBeNull();
  });
});
