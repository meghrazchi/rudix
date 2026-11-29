import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CapabilitiesEditor } from "@/components/admin/mcp/CapabilitiesEditor";
import {
  NullableNumberInput,
  TagListEditor,
} from "@/components/admin/mcp/McpInputs";
import { MCPTrustControlsSection } from "@/components/admin/mcp/MCPTrustControlsSection";

describe("CapabilitiesEditor", () => {
  it("switches between the server default and an editable list", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <CapabilitiesEditor role="member" value={null} onChange={onChange} />,
    );
    const useDefault = screen.getByRole("checkbox", {
      name: "Use server default",
    });
    expect(useDefault).toBeChecked();
    expect(screen.queryByPlaceholderText("e.g. chat.answer")).toBeNull();

    await user.click(useDefault);
    expect(onChange).toHaveBeenLastCalledWith([
      "documents.read",
      "documents.chunks.read",
      "documents.summary.read",
      "documents.compare.read",
      "pipeline.read",
    ]);

    await user.click(useDefault);
    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it("adds typed and suggested capabilities and removes them", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <CapabilitiesEditor
        role="viewer"
        value={["documents.read"]}
        onChange={onChange}
      />,
    );
    const input = screen.getByPlaceholderText("e.g. chat.answer");

    // Blank and duplicate entries are ignored.
    await user.click(screen.getByRole("button", { name: "Add" }));
    await user.type(input, "DOCUMENTS.READ{Enter}");
    expect(onChange).not.toHaveBeenCalled();

    await user.clear(input);
    await user.type(input, "  Custom.Cap  {Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["documents.read", "custom.cap"]);
    expect(input).toHaveValue("");

    const suggestion = screen.getByRole("button", { name: "chat.answer" });
    await user.click(suggestion);
    expect(onChange).toHaveBeenLastCalledWith([
      "documents.read",
      "custom.cap",
      "chat.answer",
    ]);
    expect(suggestion).toBeDisabled();

    for (const cap of ["documents.read", "custom.cap", "chat.answer"]) {
      await user.click(screen.getByRole("button", { name: `Remove ${cap}` }));
    }
    expect(onChange).toHaveBeenLastCalledWith([]);
    expect(
      screen.getByText("No capabilities — this role cannot use MCP tools."),
    ).toBeInTheDocument();
  });
});

describe("TagListEditor", () => {
  it("edits an allowlist and can return to allow-all", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <TagListEditor
        label="Allowed prompts"
        description="Prompt names"
        value={null}
        onChange={onChange}
      />,
    );
    const allowAll = screen.getByRole("checkbox", {
      name: "Allow all (no restriction)",
    });

    await user.click(allowAll);
    expect(onChange).toHaveBeenLastCalledWith([]);
    expect(
      screen.getByText("Empty — nothing is allowed for this field."),
    ).toBeInTheDocument();

    const input = screen.getByPlaceholderText("Enter value and press Enter");
    await user.type(input, " Summarize {Enter}");
    expect(onChange).toHaveBeenLastCalledWith(["summarize"]);
    await user.type(input, "compare");
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect(onChange).toHaveBeenLastCalledWith(["summarize", "compare"]);

    onChange.mockClear();
    await user.type(input, "compare{Enter}");
    await user.clear(input);
    await user.type(input, "   {Enter}");
    expect(onChange).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Remove summarize" }));
    expect(onChange).toHaveBeenLastCalledWith(["compare"]);

    await user.click(allowAll);
    expect(onChange).toHaveBeenLastCalledWith(null);
  });
});

describe("NullableNumberInput", () => {
  it("toggles the limit and reports numeric edits", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const { rerender } = render(
      <NullableNumberInput
        label="Max"
        description="Limit"
        value={null}
        onChange={onChange}
        min={256}
      />,
    );
    await user.click(screen.getByRole("checkbox", { name: "No limit" }));
    expect(onChange).toHaveBeenLastCalledWith(256);

    rerender(
      <NullableNumberInput
        label="Max"
        description="Limit"
        value={25}
        onChange={onChange}
        min={1}
      />,
    );
    await user.type(screen.getByRole("spinbutton"), "6");
    expect(onChange).toHaveBeenLastCalledWith(256);
    await user.click(screen.getByRole("checkbox", { name: "No limit" }));
    expect(onChange).toHaveBeenLastCalledWith(null);
  });
});

describe("MCPTrustControlsSection", () => {
  function renderSection(allowedRoles: string[] | null, redact = true) {
    const handlers = {
      onChangeAllowedResources: vi.fn(),
      onChangeAllowedPrompts: vi.fn(),
      onChangeAllowedCollections: vi.fn(),
      onChangeAllowedRoles: vi.fn(),
      onChangeRedactDocumentText: vi.fn(),
      onChangeMaxChunkChars: vi.fn(),
      onChangeMaxRequestBytes: vi.fn(),
      onChangeMaxResponseBytes: vi.fn(),
    };
    render(
      <MCPTrustControlsSection
        allowedResources={null}
        allowedPrompts={null}
        allowedCollections={null}
        allowedRoles={allowedRoles}
        redactDocumentText={redact}
        maxChunkChars={null}
        maxRequestBytes={null}
        maxResponseBytes={null}
        {...handlers}
      />,
    );
    return handlers;
  }

  it("warns when redaction is off and restricts every role on request", async () => {
    const user = userEvent.setup();
    const handlers = renderSection(null, false);
    expect(
      screen.getByText(/Raw document text may be returned/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "owner" })).toBeNull();

    await user.click(screen.getByRole("checkbox", { name: "Allow all roles" }));
    expect(handlers.onChangeAllowedRoles).toHaveBeenCalledWith([
      "owner",
      "admin",
      "member",
      "viewer",
    ]);
    await user.click(
      screen.getByRole("switch", { name: "Redact document text" }),
    );
    expect(handlers.onChangeRedactDocumentText).toHaveBeenCalledWith(true);
  });

  it("adds and removes single roles and lifts the restriction", async () => {
    const user = userEvent.setup();
    const handlers = renderSection(["owner"]);
    expect(screen.queryByText(/Raw document text may be returned/)).toBeNull();
    const roles = within(screen.getByRole("heading").closest("section")!);

    await user.click(roles.getByRole("checkbox", { name: "admin" }));
    expect(handlers.onChangeAllowedRoles).toHaveBeenLastCalledWith([
      "owner",
      "admin",
    ]);
    await user.click(roles.getByRole("checkbox", { name: "owner" }));
    expect(handlers.onChangeAllowedRoles).toHaveBeenLastCalledWith([]);
    await user.click(screen.getByRole("checkbox", { name: "Allow all roles" }));
    expect(handlers.onChangeAllowedRoles).toHaveBeenLastCalledWith(null);
  });
});
