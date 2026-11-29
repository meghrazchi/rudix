import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  GovernanceMcpStatus,
  GovernancePolicyState,
  ProviderSecurityPolicy,
} from "@/lib/api/admin-governance";

import { BudgetSection } from "./BudgetSection";
import { McpStatusSection } from "./McpStatusSection";
import { PolicyTogglesSection } from "./PolicyTogglesSection";
import { ProviderSecuritySection } from "./ProviderSecuritySection";

const mcp = (over: Partial<GovernanceMcpStatus> = {}): GovernanceMcpStatus =>
  ({
    feature_enable_mcp: true,
    mcp_transport: "http",
    mcp_http_host: "127.0.0.1",
    mcp_http_port: 8765,
    mcp_http_path: "/mcp",
    mcp_auth_required: true,
    mcp_rate_limit_enabled: true,
    feature_enable_external_mcp_connectors: true,
    configured_global_external_servers: 2,
    ...over,
  }) as GovernanceMcpStatus;

describe("McpStatusSection", () => {
  it("shows an unavailable state when no status was returned", () => {
    render(<McpStatusSection status={undefined} />);
    expect(screen.getByText("MCP status unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Transport")).toBeNull();
  });

  it("lists the enabled endpoint settings", () => {
    render(<McpStatusSection status={mcp()} />);
    expect(screen.getByText("127.0.0.1:8765/mcp")).toBeInTheDocument();
    expect(screen.getByText("Enabled (2 global)")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getAllByText("Enabled")).toHaveLength(2);
  });

  it("labels disabled flags as Disabled and No", () => {
    render(
      <McpStatusSection
        status={mcp({
          feature_enable_mcp: false,
          mcp_auth_required: false,
          mcp_rate_limit_enabled: false,
          feature_enable_external_mcp_connectors: false,
        })}
      />,
    );
    expect(screen.getAllByText("Disabled")).toHaveLength(3);
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(screen.getByText("Transport")).toBeInTheDocument();
  });
});

const policy = {
  agentic_mode_enabled: false,
  mcp_exposure_enabled: true,
  allow_side_effect_tools: false,
} as unknown as GovernancePolicyState;

describe("PolicyTogglesSection", () => {
  it("reports each toggle with its policy key and new value", async () => {
    const onToggle = vi.fn();
    const user = userEvent.setup();
    render(
      <PolicyTogglesSection
        policy={policy}
        selectedSideEffectTools={[]}
        sideEffectAck={false}
        onTogglePolicyBoolean={onToggle}
        onSideEffectAckChange={vi.fn()}
      />,
    );
    await user.click(screen.getByLabelText("Enable agentic mode"));
    expect(onToggle).toHaveBeenLastCalledWith("agentic_mode_enabled", true);
    await user.click(
      screen.getByLabelText("Allow MCP exposure for this organization"),
    );
    expect(onToggle).toHaveBeenLastCalledWith("mcp_exposure_enabled", false);
    await user.click(screen.getByLabelText("Allow side-effect tools"));
    expect(onToggle).toHaveBeenLastCalledWith("allow_side_effect_tools", true);
    expect(screen.queryByText(/I acknowledge side-effect tools/)).toBeNull();
  });

  it("asks for an acknowledgement once side-effect tools are selected", async () => {
    const onAck = vi.fn();
    const user = userEvent.setup();
    render(
      <PolicyTogglesSection
        policy={policy}
        selectedSideEffectTools={["create_ticket"]}
        sideEffectAck={false}
        onTogglePolicyBoolean={vi.fn()}
        onSideEffectAckChange={onAck}
      />,
    );
    await user.click(screen.getByLabelText(/I acknowledge side-effect tools/));
    expect(onAck).toHaveBeenCalledWith(true);
  });
});

describe("BudgetSection invalid input", () => {
  const budgets = {
    max_steps: 5,
    max_tool_calls_per_run: 10,
    max_tool_timeout_ms: 1000,
    max_tool_input_bytes: 100,
    max_tool_output_bytes: 200,
    max_tool_retry_attempts: 2,
    max_total_tokens: null,
    max_total_cost_usd: null,
  };
  const budgetPolicy = { budgets } as unknown as GovernancePolicyState;

  it.each([
    ["Max steps", "max_steps"],
    ["Max tool calls / run", "max_tool_calls_per_run"],
    ["Max tool timeout (ms)", "max_tool_timeout_ms"],
    ["Max input bytes", "max_tool_input_bytes"],
    ["Max output bytes", "max_tool_output_bytes"],
    ["Max retry attempts", "max_tool_retry_attempts"],
  ] as const)(
    "keeps the current %s when the field is cleared",
    async (label, key) => {
      const onChange = vi.fn();
      render(<BudgetSection policy={budgetPolicy} onPolicyChange={onChange} />);
      await userEvent.clear(screen.getByLabelText(label));
      expect(onChange.mock.calls.at(-1)![0].budgets[key]).toBe(budgets[key]);
    },
  );
});

describe("ProviderSecuritySection cloud acknowledgement", () => {
  it("asks for it when local-only is on but cloud fallback is allowed", () => {
    const secure: ProviderSecurityPolicy = {
      local_only_mode: true,
      cloud_fallback_allowed: true,
      allowed_provider_profiles: [],
      admin_only_model_selection: true,
      retention_warning_acknowledged: false,
    };
    render(
      <ProviderSecuritySection
        policy={secure}
        cloudFallbackAck={false}
        onPolicyChange={vi.fn()}
        onCloudFallbackAckChange={vi.fn()}
      />,
    );
    expect(
      screen.getByLabelText(/I acknowledge cloud access/),
    ).not.toBeChecked();
  });
});
