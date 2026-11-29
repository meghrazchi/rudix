import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  OrgToolPolicyOverride,
  ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";

import { ToolPolicyTable } from "./ToolPolicyTable";

const tool = (
  over: Partial<ToolPolicyOverrideState>,
): ToolPolicyOverrideState =>
  ({
    tool_name: "search_documents",
    enabled: true,
    approval_required: false,
    required_roles: ["admin", "member"],
    max_calls_per_run: 5,
    max_input_bytes: 1000,
    max_output_bytes: 2000,
    timeout_ms: 3000,
    max_retry_attempts: 1,
    is_overridden: false,
    ...over,
  }) as ToolPolicyOverrideState;

const TOOLS = [
  tool({}),
  tool({
    tool_name: "documents.delete",
    enabled: false,
    approval_required: true,
    required_roles: ["owner"],
    max_calls_per_run: 1,
    is_overridden: true,
  }),
];

function setup(overrides: Record<string, OrgToolPolicyOverride> = {}) {
  const onSave = vi.fn();
  const onDelete = vi.fn();
  render(
    <ToolPolicyTable
      resolvedTools={TOOLS}
      overrideByName={overrides}
      onSave={onSave}
      onDelete={onDelete}
      isSaving={false}
    />,
  );
  return { onSave, onDelete };
}

function row(name: string): HTMLElement {
  return screen.getByText(name).closest("tr") as HTMLElement;
}

describe("ToolPolicyTable", () => {
  it("summarises each tool's resolved policy", () => {
    setup();
    const open = within(row("search_documents"));
    expect(open.getByText("No")).toBeInTheDocument();
    expect(open.getByText("admin, member")).toBeInTheDocument();
    expect(open.getByText("Default")).toBeInTheDocument();
    const locked = within(row("documents.delete"));
    expect(locked.getByText("Yes")).toBeInTheDocument();
    expect(locked.getByText("owner")).toBeInTheDocument();
    expect(locked.getByText("Custom")).toBeInTheDocument();
  });

  it("saves an override for the edited tool and closes the form", async () => {
    const { onSave } = setup();
    const user = userEvent.setup();
    await user.click(
      within(row("search_documents")).getByRole("button", { name: "Edit" }),
    );
    await user.type(screen.getByLabelText(/Max calls\/run/), "9");
    await user.click(screen.getByRole("button", { name: "Save override" }));
    expect(onSave).toHaveBeenCalledWith(
      "search_documents",
      expect.objectContaining({
        tool_name: "search_documents",
        enabled: true,
        max_calls_per_run: 9,
      }),
    );
    expect(
      screen.queryByRole("button", { name: "Save override" }),
    ).not.toBeInTheDocument();
  });

  it("removes an existing override and closes the form", async () => {
    const { onDelete } = setup({
      "documents.delete": {
        tool_name: "documents.delete",
        enabled: false,
      } as OrgToolPolicyOverride,
    });
    const user = userEvent.setup();
    await user.click(
      within(row("documents.delete")).getByRole("button", { name: "Edit" }),
    );
    await user.click(screen.getByRole("button", { name: "Remove override" }));
    expect(onDelete).toHaveBeenCalledWith("documents.delete");
    expect(screen.getByText("documents.delete")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Remove override" }),
    ).not.toBeInTheDocument();
  });

  it("cancels editing without calling back", async () => {
    const { onSave, onDelete } = setup();
    const user = userEvent.setup();
    await user.click(
      within(row("search_documents")).getByRole("button", { name: "Edit" }),
    );
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onSave).not.toHaveBeenCalled();
    expect(onDelete).not.toHaveBeenCalled();
    expect(
      within(row("search_documents")).getByRole("button", { name: "Edit" }),
    ).toBeInTheDocument();
  });
});
