import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PlannerCriticSection } from "@/components/chat/trust-panel/PlannerCriticSection";
import { ToolOrchestrationSection } from "@/components/chat/trust-panel/ToolOrchestrationSection";
import { renderWithProviders } from "@/test/render";

function planner(overrides: Record<string, unknown> = {}) {
  return {
    strategy: "standard",
    high_risk: false,
    critic_severity: "none",
    critic_warnings: [],
    refiner_applied: false,
    draft_changed: false,
    unsupported_claims_removed: 0,
    ...overrides,
  } as never;
}

describe("PlannerCriticSection", () => {
  it("renders nothing for null or an uneventful standard plan", () => {
    const a = renderWithProviders(
      <PlannerCriticSection plannerCritic={null} />,
    );
    expect(a.container).toBeEmptyDOMElement();
    const b = renderWithProviders(
      <PlannerCriticSection plannerCritic={planner()} />,
    );
    expect(b.container).toBeEmptyDOMElement();
  });

  it("renders a known strategy with every optional row", () => {
    renderWithProviders(
      <PlannerCriticSection
        plannerCritic={planner({
          strategy: "comparison",
          high_risk: true,
          critic_severity: "medium",
          refiner_applied: true,
          draft_changed: true,
          unsupported_claims_removed: 2,
          critic_warnings: [
            { code: "W_ONE", severity: "high", detail: "bad one" },
            { code: "W_TWO", severity: "mystery", detail: "odd" },
          ],
        })}
      />,
    );
    expect(screen.getByText("Answer Pipeline")).toBeInTheDocument();
    expect(screen.getByText("Comparison")).toBeInTheDocument();
    expect(screen.getByText("High-risk review")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getAllByText("medium")[0]).toHaveClass("text-app-warning");
    expect(screen.getByText("Applied - answer revised")).toBeInTheDocument();
    expect(screen.getByText("Claims removed")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Critic warnings")).toBeInTheDocument();
    expect(screen.getByText("high")).toBeInTheDocument();
    expect(screen.getByText("W_ONE")).toBeInTheDocument();
    expect(screen.getByText(/bad one/)).toBeInTheDocument();
    // unknown severity is shown verbatim with the fallback (low) badge style
    expect(screen.getByText("mystery").className).toContain("app-warning");
  });

  it("shows an unchanged refiner, unknown strategy and unknown severity", () => {
    renderWithProviders(
      <PlannerCriticSection
        plannerCritic={planner({
          strategy: "custom_plan",
          critic_severity: "weird",
          refiner_applied: true,
          draft_changed: false,
        })}
      />,
    );
    expect(screen.getByText("custom_plan")).toBeInTheDocument();
    expect(screen.getByText("weird")).toHaveClass("text-app-ink");
    expect(screen.getByText("Applied - no changes")).toBeInTheDocument();
    expect(screen.queryByText("Critic warnings")).not.toBeInTheDocument();
    expect(screen.queryByText("High-risk review")).not.toBeInTheDocument();
  });

  it("renders a standard plan that still has warnings", () => {
    renderWithProviders(
      <PlannerCriticSection
        plannerCritic={planner({
          critic_warnings: [{ code: "W", severity: "low", detail: "d" }],
        })}
      />,
    );
    expect(screen.getByText("Standard")).toBeInTheDocument();
    expect(screen.getByText("low")).toBeInTheDocument();
  });
});

function tools(overrides: Record<string, unknown> = {}) {
  return {
    enabled: true,
    tool_count: 4,
    authorized_count: 3,
    denied_count: 1,
    tool_calls: [],
    ...overrides,
  } as never;
}

describe("ToolOrchestrationSection", () => {
  it("renders nothing when null or disabled", () => {
    const a = renderWithProviders(
      <ToolOrchestrationSection toolOrchestration={null} />,
    );
    expect(a.container).toBeEmptyDOMElement();
    const b = renderWithProviders(
      <ToolOrchestrationSection
        toolOrchestration={tools({ enabled: false })}
      />,
    );
    expect(b.container).toBeEmptyDOMElement();
  });

  it("shows counts and hides the denied row and list when nothing was denied", () => {
    renderWithProviders(
      <ToolOrchestrationSection
        toolOrchestration={tools({
          denied_count: 0,
          tool_calls: [{ tool_name: "search", authorized: true }],
        })}
      />,
    );
    expect(screen.getByText("Tools evaluated")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
    expect(screen.getByText("Authorized")).toBeInTheDocument();
    expect(screen.queryByText("Denied")).not.toBeInTheDocument();
    expect(screen.queryByText("search")).not.toBeInTheDocument();
  });

  it("lists denied calls with known, custom and missing denial reasons", () => {
    renderWithProviders(
      <ToolOrchestrationSection
        toolOrchestration={tools({
          denied_count: 3,
          authorized_count: 7,
          tool_calls: [
            {
              tool_name: "t1",
              authorized: false,
              denial_reason: "insufficient_role",
            },
            {
              tool_name: "t2",
              authorized: false,
              denial_reason: "custom_reason",
            },
            { tool_name: "t3", authorized: false, denial_reason: null },
            { tool_name: "ok", authorized: true },
          ],
        })}
      />,
    );
    expect(screen.getByText("3")).toHaveClass("text-app-warning");
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Insufficient role")).toBeInTheDocument();
    expect(screen.getByText("custom_reason")).toBeInTheDocument();
    expect(screen.getAllByText("Denied")).toHaveLength(2);
    expect(screen.queryByText("ok")).not.toBeInTheDocument();
  });
});
