import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTroubleshootingBundlePage } from "@/components/admin/AdminTroubleshootingBundlePage";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";
import { testSession } from "@/test/session";

const { api, access } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
  access: { allowed: true, isLoading: false },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));
vi.mock("@/lib/use-permissions", async (original) => ({
  ...(await original<object>()),
  useEffectivePermissions: () => ({
    hasPermission: (name: string) =>
      access.allowed && name === "security_center:view",
    isLoading: access.isLoading,
  }),
}));

const EXPORT = "/admin/troubleshooting-bundle/export";
const ID = "123e4567-e89b-12d3-a456-426614174000";
const open = () =>
  renderWithProviders(<AdminTroubleshootingBundlePage />, {
    session: testSession("admin"),
  });
const which = () => screen.getByRole("combobox", { name: /^Which one/ });
/** Pastes the ID of an item that is not in the list. */
async function pasteId(value: string) {
  fireEvent.change(which(), { target: { value } });
  fireEvent.mouseDown(
    await screen.findByRole("option", { name: /Use this ID/ }),
  );
}
const download = () =>
  fireEvent.click(screen.getByRole("button", { name: "Download file" }));
const sent = () => api.current.callsTo(EXPORT, "POST");

let names: string[];
beforeEach(() => {
  access.allowed = true;
  access.isLoading = false;
  api.current = createFakeApi();
  api.current.reply({
    [`POST ${EXPORT}`]: new Blob(["{}"]),
    "/chat/sessions": { items: [] },
    "/admin/failed-jobs": { items: [] },
  });
  names = [];
  vi.stubGlobal(
    "URL",
    Object.assign(URL, {
      createObjectURL: vi.fn(() => "blob:bundle"),
      revokeObjectURL: vi.fn(),
    }),
  );
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    names.push(this.download);
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("troubleshooting file", () => {
  it("is refused without the permission", () => {
    access.allowed = false;
    open();
    expect(
      screen.queryByRole("button", { name: "Download file" }),
    ).not.toBeInTheDocument();
  });

  it("does not refuse while the permissions load", () => {
    access.allowed = false;
    access.isLoading = true;
    open();
    expect(
      screen.getByRole("button", { name: "Download file" }),
    ).toBeInTheDocument();
  });

  it("leaves out everything private by default", async () => {
    open();
    await pasteId(` ${ID} `);
    download();
    expect(await screen.findByRole("status")).toHaveTextContent(
      /^The file bundle_chat_message_.+\.json was downloaded\.$/,
    );
    expect(names).toEqual([
      expect.stringMatching(/^bundle_chat_message_.+\.json$/),
    ]);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:bundle");
    expect(sent()[0]!.json).toEqual({
      source_type: "chat_message",
      source_id: ID,
      include_markdown: false,
      redaction: {
        redact_prompts: true,
        redact_snippets: true,
        redact_pii: true,
        redact_source_content: true,
        include_redacted_logs: true,
      },
    });
  });

  it("sends the chosen kind, format and rules", async () => {
    open();
    fireEvent.change(screen.getByLabelText("Kind"), {
      target: { value: "failed_job" },
    });
    fireEvent.change(screen.getByLabelText("Format"), {
      target: { value: "md" },
    });
    await pasteId(ID);
    for (const name of [
      "Questions and instructions to the model",
      "Passages from documents",
      "File names and content of sources",
      "Personal data",
      "Processing log",
    ]) {
      fireEvent.click(screen.getByRole("checkbox", { name }));
    }
    download();
    await waitFor(() => expect(names).toHaveLength(1));
    expect(names[0]).toMatch(/^bundle_failed_job_.+\.md$/);
    expect(sent()[0]!.json).toEqual({
      source_type: "failed_job",
      source_id: ID,
      include_markdown: true,
      redaction: {
        redact_prompts: false,
        redact_snippets: false,
        redact_pii: false,
        redact_source_content: false,
        include_redacted_logs: false,
      },
    });
  });

  it("asks for a choice, and drops it when the kind changes", async () => {
    open();
    download();
    expect(screen.getByRole("alert")).toHaveTextContent("Choose one");
    expect(sent()).toHaveLength(0);
    await pasteId(ID);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Kind"), {
      target: { value: "document" },
    });
    expect(which()).toHaveValue("");
  });

  it.each([
    [404, "Nothing with this kind and ID was found in your organization."],
    [500, "Collecting failed"],
  ])("explains a failure with status %i", async (status, text) => {
    api.current.reply({
      [`POST ${EXPORT}`]: apiFailure(status, "Collecting failed"),
    });
    open();
    await pasteId(ID);
    download();
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(names).toEqual([]);
  });
});
