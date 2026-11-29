import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  OrgToolPolicyOverride,
  ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";

import { ToolPolicyOverrideForm } from "./ToolPolicyOverrideForm";

const resolved = {
  approval_required: false,
  required_roles: ["owner", "admin"],
  max_calls_per_run: 4,
  max_input_bytes: 100,
  max_output_bytes: 200,
  timeout_ms: 3000,
  max_retry_attempts: 2,
} as unknown as ToolPolicyOverrideState;

function setup(existing: Partial<OrgToolPolicyOverride> | null = null) {
  const props = {
    onSave: vi.fn(),
    onDelete: vi.fn(),
    onCancel: vi.fn(),
  };
  render(
    <ToolPolicyOverrideForm
      toolName="search_docs"
      existing={existing as OrgToolPolicyOverride | null}
      resolved={resolved}
      isSaving={false}
      {...props}
    />,
  );
  return props;
}

describe("ToolPolicyOverrideForm", () => {
  it("shows resolved defaults in labels and saves an empty draft as inherit", async () => {
    const { onSave } = setup();
    expect(screen.getByText("search_docs")).toBeVisible();
    expect(screen.getByText(/Timeout ms \(default: 3000\)/)).toBeVisible();
    expect(
      screen.getByText(/Required roles \(default: owner, admin\)/),
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Remove override" }),
    ).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Save override" }),
    );
    expect(onSave).toHaveBeenCalledWith({
      tool_name: "search_docs",
      enabled: true,
      approval_required: undefined,
      required_roles: undefined,
      max_calls_per_run: undefined,
      max_input_bytes: undefined,
      max_output_bytes: undefined,
      timeout_ms: undefined,
      max_retry_attempts: undefined,
    });
  });

  it("parses entered values: booleans, lowercased roles, integers", async () => {
    const { onSave } = setup();
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.type(
      screen.getByPlaceholderText("true / false / (inherit)"),
      "false",
    );
    await userEvent.type(
      screen.getByPlaceholderText("owner, admin"),
      " Admin, ,REVIEWER ",
    );
    const inherit = screen.getAllByPlaceholderText("inherit");
    await userEvent.type(inherit[0], "7");
    await userEvent.type(inherit[1], "1024");
    await userEvent.type(inherit[2], "2048");
    await userEvent.type(inherit[3], "500");
    await userEvent.type(inherit[4], "abc");
    await userEvent.click(
      screen.getByRole("button", { name: "Save override" }),
    );
    expect(onSave).toHaveBeenCalledWith({
      tool_name: "search_docs",
      enabled: false,
      approval_required: false,
      required_roles: ["admin", "reviewer"],
      max_calls_per_run: 7,
      max_input_bytes: 1024,
      max_output_bytes: 2048,
      timeout_ms: 500,
      max_retry_attempts: undefined,
    });
  });

  it("prefills from an existing override and supports delete and cancel", async () => {
    const { onDelete, onCancel, onSave } = setup({
      tool_name: "search_docs",
      enabled: false,
      approval_required: true,
      required_roles: ["owner"],
      max_calls_per_run: 3,
      max_input_bytes: 10,
      max_output_bytes: 20,
      timeout_ms: 30,
      max_retry_attempts: 1,
    });
    expect(screen.getByDisplayValue("true")).toBeVisible();
    expect(screen.getByDisplayValue("owner")).toBeVisible();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove override" }),
    );
    expect(onDelete).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    await userEvent.click(
      screen.getByRole("button", { name: "Save override" }),
    );
    expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({
        approval_required: true,
        required_roles: ["owner"],
        max_calls_per_run: 3,
        max_retry_attempts: 1,
        enabled: false,
      }),
    );
  });

  it("disables save and delete while saving", () => {
    render(
      <ToolPolicyOverrideForm
        toolName="t"
        existing={{ tool_name: "t" } as OrgToolPolicyOverride}
        resolved={resolved}
        onSave={vi.fn()}
        onDelete={vi.fn()}
        onCancel={vi.fn()}
        isSaving
      />,
    );
    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Remove override" }),
    ).toBeDisabled();
  });
});
