import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DefaultRunBudgetSection } from "./DefaultRunBudgetSection";
import { ToolPolicyTable } from "./ToolPolicyTable";
import type { ToolPolicyOverrideState } from "@/lib/api/admin-agent-policy";

describe("DefaultRunBudgetSection", () => {
  it("lists the environment defaults", () => {
    render(
      <DefaultRunBudgetSection
        budget={{
          runtime_mode: "tool_loop",
          max_steps: 12,
          max_tool_calls_per_run: 30,
          max_total_tokens: 200000,
          max_total_cost_usd: 1,
          tool_spec_max_tokens: 250,
        }}
      />,
    );
    expect(screen.getByText("Default run budgets")).toBeInTheDocument();
    expect(screen.getByText("tool_loop")).toBeInTheDocument();
    expect(screen.getByText("200000")).toBeInTheDocument();
    expect(screen.getByText("250")).toBeInTheDocument();
  });
});

describe("ToolPolicyTable spec tokens", () => {
  const base = {
    enabled: true,
    approval_required: false,
    required_roles: ["admin"],
    max_calls_per_run: 5,
    max_input_bytes: 1,
    max_output_bytes: 1,
    timeout_ms: 1,
    max_retry_attempts: 0,
    is_overridden: false,
  };
  it("shows spec tokens, an over-budget tool, and a tool without a spec", () => {
    const tools = [
      { ...base, tool_name: "a", spec_tokens: 120, within_spec_budget: true },
      { ...base, tool_name: "b", spec_tokens: 400, within_spec_budget: false },
      { ...base, tool_name: "c", spec_tokens: null, within_spec_budget: null },
    ] as ToolPolicyOverrideState[];
    render(
      <ToolPolicyTable
        resolvedTools={tools}
        overrideByName={{}}
        onSave={() => {}}
        onDelete={() => {}}
        isSaving={false}
      />,
    );
    expect(screen.getByTitle("Within budget")).toHaveTextContent("120");
    expect(screen.getByTitle("Over budget (not offered)")).toHaveTextContent(
      "400",
    );
    expect(screen.getByText("Not offered to the loop")).toBeInTheDocument();
  });
});
