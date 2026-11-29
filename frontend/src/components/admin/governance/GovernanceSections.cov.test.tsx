import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  GovernancePolicyState,
  ProviderSecurityPolicy,
} from "@/lib/api/admin-governance";

import { BudgetSection } from "./BudgetSection";
import { ProviderSecuritySection } from "./ProviderSecuritySection";

const policy = {
  budgets: {
    max_steps: 5,
    max_tool_calls_per_run: 10,
    max_tool_timeout_ms: 1000,
    max_tool_input_bytes: 100,
    max_tool_output_bytes: 200,
    max_tool_retry_attempts: 2,
    max_total_tokens: null,
    max_total_cost_usd: null,
  },
} as unknown as GovernancePolicyState;

describe("BudgetSection", () => {
  it("updates each budget field via the parsed value, keeping others", async () => {
    const onChange = vi.fn();
    render(<BudgetSection policy={policy} onPolicyChange={onChange} />);
    const fields: Array<[string, string, number]> = [
      ["Max steps", "max_steps", 5],
      ["Max tool calls / run", "max_tool_calls_per_run", 10],
      ["Max tool timeout (ms)", "max_tool_timeout_ms", 1000],
      ["Max input bytes", "max_tool_input_bytes", 100],
      ["Max output bytes", "max_tool_output_bytes", 200],
      ["Max retry attempts", "max_tool_retry_attempts", 2],
    ];
    for (const [label, key, current] of fields) {
      onChange.mockClear();
      const input = screen.getByLabelText(label);
      expect(input).toHaveValue(String(current));
      await userEvent.type(input, "1");
      const next = onChange.mock.calls.at(-1)![0];
      expect(next.budgets[key]).toBe(Number(`${current}1`));
      expect(next.budgets.max_steps).toBe(
        key === "max_steps" ? 51 : policy.budgets.max_steps,
      );
    }
  });

  it("falls back to the current value for invalid integers", async () => {
    const onChange = vi.fn();
    render(<BudgetSection policy={policy} onPolicyChange={onChange} />);
    await userEvent.type(screen.getByLabelText("Max steps"), "x");
    expect(onChange.mock.calls.at(-1)![0].budgets.max_steps).toBe(5);
  });

  it("maps optional token and cost fields to numbers or null", async () => {
    const onChange = vi.fn();
    render(<BudgetSection policy={policy} onPolicyChange={onChange} />);
    await userEvent.type(
      screen.getByLabelText("Max total tokens (optional)"),
      "7",
    );
    expect(onChange.mock.calls.at(-1)![0].budgets.max_total_tokens).toBe(7);
    fireEvent.change(screen.getByLabelText("Max total cost USD (optional)"), {
      target: { value: "2.5" },
    });
    expect(onChange.mock.calls.at(-1)![0].budgets.max_total_cost_usd).toBe(2.5);
  });

  it("shows existing optional budgets and clears them to null", async () => {
    const onChange = vi.fn();
    const withTokens = {
      ...policy,
      budgets: {
        ...policy.budgets,
        max_total_tokens: 3,
        max_total_cost_usd: 1.5,
      },
    } as GovernancePolicyState;
    render(<BudgetSection policy={withTokens} onPolicyChange={onChange} />);
    const tokens = screen.getByLabelText("Max total tokens (optional)");
    expect(tokens).toHaveValue("3");
    await userEvent.clear(tokens);
    expect(onChange.mock.calls.at(-1)![0].budgets.max_total_tokens).toBeNull();
    await userEvent.clear(
      screen.getByLabelText("Max total cost USD (optional)"),
    );
    expect(
      onChange.mock.calls.at(-1)![0].budgets.max_total_cost_usd,
    ).toBeNull();
  });
});

const secure = (
  over: Partial<ProviderSecurityPolicy> = {},
): ProviderSecurityPolicy => ({
  local_only_mode: false,
  cloud_fallback_allowed: false,
  allowed_provider_profiles: ["local"],
  admin_only_model_selection: true,
  retention_warning_acknowledged: false,
  ...over,
});

function renderSecurity(p: ProviderSecurityPolicy, ack = false) {
  const onPolicyChange = vi.fn();
  const onAck = vi.fn();
  render(
    <ProviderSecuritySection
      policy={p}
      cloudFallbackAck={ack}
      onPolicyChange={onPolicyChange}
      onCloudFallbackAckChange={onAck}
    />,
  );
  return { onPolicyChange, onAck };
}

describe("ProviderSecuritySection", () => {
  it("toggles each policy flag and merges into the policy", async () => {
    const { onPolicyChange } = renderSecurity(secure());
    await userEvent.click(screen.getByLabelText(/^Local-only mode/));
    expect(onPolicyChange).toHaveBeenLastCalledWith(
      secure({ local_only_mode: true }),
    );
    await userEvent.click(screen.getByLabelText(/^Allow cloud fallback/));
    expect(onPolicyChange).toHaveBeenLastCalledWith(
      secure({ cloud_fallback_allowed: true }),
    );
    await userEvent.click(screen.getByLabelText(/^Admin-only model selection/));
    expect(onPolicyChange).toHaveBeenLastCalledWith(
      secure({ admin_only_model_selection: false }),
    );
  });

  it("parses the allowed profiles list, trimming and dropping blanks", async () => {
    const { onPolicyChange } = renderSecurity(
      secure({ allowed_provider_profiles: [] }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("e.g. local, openai"),
      "a",
    );
    expect(
      onPolicyChange.mock.calls.at(-1)![0].allowed_provider_profiles,
    ).toEqual(["a"]);
  });

  it("requires cloud acknowledgement when cloud may be used and resets it otherwise", async () => {
    const { onAck } = renderSecurity(secure());
    const ack = screen.getByLabelText(/I acknowledge cloud access/);
    await userEvent.click(ack);
    expect(onAck).toHaveBeenLastCalledWith(true);
    await userEvent.click(screen.getByLabelText(/^Admin-only model selection/));
    expect(onAck).toHaveBeenLastCalledWith(false);
  });

  it("keeps the acknowledgement when turning off local-only mode", async () => {
    const { onAck } = renderSecurity(
      secure({ local_only_mode: true, cloud_fallback_allowed: false }),
      true,
    );
    expect(screen.queryByLabelText(/I acknowledge cloud access/)).toBeNull();
    await userEvent.click(screen.getByLabelText(/^Local-only mode/));
    expect(onAck).not.toHaveBeenCalled();
  });

  it("shows the retention acknowledgement only in local-only mode", async () => {
    const { onPolicyChange } = renderSecurity(
      secure({ local_only_mode: true }),
    );
    await userEvent.click(screen.getByLabelText(/I confirm that logs/));
    expect(onPolicyChange).toHaveBeenLastCalledWith(
      secure({ local_only_mode: true, retention_warning_acknowledged: true }),
    );
  });

  it("hides retention acknowledgement when not local-only", () => {
    renderSecurity(secure());
    expect(screen.queryByLabelText(/I confirm that logs/)).toBeNull();
  });
});
