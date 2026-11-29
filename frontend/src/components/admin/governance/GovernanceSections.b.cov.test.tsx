import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ExternalServersSection } from "@/components/admin/governance/ExternalServersSection";
import { ToolAllowlistSection } from "@/components/admin/governance/ToolAllowlistSection";
import { DEFAULT_NEW_SERVER } from "@/components/admin/governance/utils";
import type {
  GovernancePolicyResponse,
  GovernancePolicyState,
} from "@/lib/api/admin-governance";

const POLICY: GovernancePolicyState = {
  agentic_mode_enabled: true,
  mcp_exposure_enabled: false,
  allow_side_effect_tools: false,
  allowed_tool_names: ["read_tool"],
  budgets: {
    max_steps: 1,
    max_tool_calls_per_run: 1,
    max_tool_timeout_ms: 1,
    max_tool_input_bytes: 1,
    max_tool_output_bytes: 1,
    max_tool_retry_attempts: 1,
    max_total_tokens: null,
    max_total_cost_usd: null,
  },
  external_mcp_servers: [
    {
      server_id: "old",
      enabled: true,
      transport: "streamable_http",
      base_url: "https://old.example.com",
      auth_type: "none",
      auth_header_name: null,
      auth_secret_ref: null,
      allow_tools: ["x", "y"],
      read_only_tools: [],
      side_effect_tools: [],
      required_roles: ["admin"],
      expose_on_mcp_surface: false,
      approval_required_for_side_effect: true,
    },
  ],
  provider_security: {
    local_only_mode: false,
    cloud_fallback_allowed: true,
    allowed_provider_profiles: [],
    admin_only_model_selection: true,
    retention_warning_acknowledged: false,
  },
  audit_log_retention_days: null,
};

const TOOLS: GovernancePolicyResponse["tool_catalog"] = [
  {
    name: "read_tool",
    capability: "docs.read",
    effect_policy: "read_only",
    surfaces: ["api"],
    required_roles: ["admin"],
    approval_required: false,
  },
  {
    name: "write_tool",
    capability: "docs.write",
    effect_policy: "side_effect",
    surfaces: ["api"],
    required_roles: ["admin"],
    approval_required: true,
  },
];

describe("ToolAllowlistSection", () => {
  it("renders tools with effect labels and checked state", () => {
    render(
      <ToolAllowlistSection
        policy={POLICY}
        tools={TOOLS}
        onAllowedToolsChange={vi.fn()}
      />,
    );
    expect(screen.getByLabelText(/read_tool/)).toBeChecked();
    expect(screen.getByLabelText(/write_tool/)).not.toBeChecked();
    expect(screen.getByText("side_effect")).toBeInTheDocument();
    expect(screen.getByText("docs.write")).toBeInTheDocument();
  });

  it("adds and removes tools without duplicates", () => {
    const onChange = vi.fn();
    render(
      <ToolAllowlistSection
        policy={POLICY}
        tools={TOOLS}
        onAllowedToolsChange={onChange}
      />,
    );
    fireEvent.click(screen.getByLabelText(/write_tool/));
    expect(onChange).toHaveBeenLastCalledWith(["read_tool", "write_tool"]);
    fireEvent.click(screen.getByLabelText(/read_tool/));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
});

describe("ExternalServersSection", () => {
  it("shows the empty state when no servers exist", () => {
    render(
      <ExternalServersSection
        policy={{ ...POLICY, external_mcp_servers: [] }}
        onPolicyChange={vi.fn()}
        newServer={DEFAULT_NEW_SERVER}
        onNewServerChange={vi.fn()}
      />,
    );
    expect(screen.getByText("No external MCP servers")).toBeInTheDocument();
    expect(screen.getByText("0 configured")).toBeInTheDocument();
  });

  it("lists servers and removes one", () => {
    const onPolicyChange = vi.fn();
    render(
      <ExternalServersSection
        policy={POLICY}
        onPolicyChange={onPolicyChange}
        newServer={DEFAULT_NEW_SERVER}
        onNewServerChange={vi.fn()}
      />,
    );
    expect(screen.getByText(/secret_ref=n\/a/)).toBeInTheDocument();
    expect(screen.getByText(/allow_tools=x, y/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(onPolicyChange.mock.calls[0][0].external_mcp_servers).toEqual([]);
  });

  it("propagates every form field change", () => {
    const onNew = vi.fn();
    render(
      <ExternalServersSection
        policy={POLICY}
        onPolicyChange={vi.fn()}
        newServer={DEFAULT_NEW_SERVER}
        onNewServerChange={onNew}
      />,
    );
    const set = (ph: string, value: string) =>
      fireEvent.change(screen.getByPlaceholderText(ph), { target: { value } });
    set("server_id", "s");
    expect(onNew.mock.lastCall![0].server_id).toBe("s");
    set("https://server.example.com/mcp", "https://s");
    expect(onNew.mock.lastCall![0].base_url).toBe("https://s");
    set("secret ref", "ref");
    expect(onNew.mock.lastCall![0].auth_secret_ref).toBe("ref");
    set("auth header name (optional)", "H");
    expect(onNew.mock.lastCall![0].auth_header_name).toBe("H");
    set("allow tools (comma list)", "a,b");
    expect(onNew.mock.lastCall![0].allow_tools).toBe("a,b");
    fireEvent.change(screen.getByDisplayValue("auth: none"), {
      target: { value: "bearer" },
    });
    expect(onNew.mock.lastCall![0].auth_type).toBe("bearer");
    fireEvent.click(screen.getByLabelText("Enabled"));
    expect(onNew.mock.lastCall![0].enabled).toBe(false);
    fireEvent.click(screen.getByLabelText("Expose on MCP surface"));
    expect(onNew.mock.lastCall![0].expose_on_mcp_surface).toBe(true);
    fireEvent.click(
      screen.getByLabelText("Require approvals for side effects"),
    );
    expect(onNew.mock.lastCall![0].approval_required_for_side_effect).toBe(
      false,
    );
  });

  it("ignores Add server without id and url", () => {
    const onPolicyChange = vi.fn();
    render(
      <ExternalServersSection
        policy={POLICY}
        onPolicyChange={onPolicyChange}
        newServer={{ ...DEFAULT_NEW_SERVER, server_id: "  ", base_url: "u" }}
        onNewServerChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Add server" }));
    expect(onPolicyChange).not.toHaveBeenCalled();
  });

  it("replaces a server with the same id and resets the form", () => {
    const onPolicyChange = vi.fn();
    const onNew = vi.fn();
    render(
      <ExternalServersSection
        policy={POLICY}
        onPolicyChange={onPolicyChange}
        newServer={{
          ...DEFAULT_NEW_SERVER,
          server_id: " old ",
          base_url: " https://new.example.com ",
          allow_tools: "p, q",
          auth_secret_ref: "  ",
        }}
        onNewServerChange={onNew}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Add server" }));
    const servers = onPolicyChange.mock.calls[0][0].external_mcp_servers;
    expect(servers).toHaveLength(1);
    expect(servers[0]).toMatchObject({
      server_id: "old",
      base_url: "https://new.example.com",
      allow_tools: ["p", "q"],
      auth_secret_ref: null,
      required_roles: ["owner", "admin"],
    });
    expect(onNew).toHaveBeenCalledWith(DEFAULT_NEW_SERVER);
  });
});
