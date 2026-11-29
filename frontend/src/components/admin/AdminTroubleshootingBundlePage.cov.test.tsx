import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTroubleshootingBundlePage } from "@/components/admin/AdminTroubleshootingBundlePage";

const perms = vi.hoisted(() => ({
  allowed: true,
  loading: false,
}));

const api = vi.hoisted(() => ({
  exportTroubleshootingBundle: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    hasPermission: (p: string) => perms.allowed && p === "security_center:view",
    isLoading: perms.loading,
  }),
}));

vi.mock("@/lib/api/troubleshooting-bundle", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/troubleshooting-bundle")>();
  return {
    ...actual,
    exportTroubleshootingBundle: api.exportTroubleshootingBundle,
  };
});

const UUID = "123e4567-e89b-12d3-a456-426614174000";

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminTroubleshootingBundlePage />
    </QueryClientProvider>,
  );
}

describe("AdminTroubleshootingBundlePage", () => {
  let clicked: string[];

  beforeEach(() => {
    vi.clearAllMocks();
    perms.allowed = true;
    perms.loading = false;
    clicked = [];
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows access denied without the security center permission", () => {
    perms.allowed = false;
    renderPage();
    expect(screen.getByText("Access Denied")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export Bundle" }),
    ).not.toBeInTheDocument();
  });

  it("keeps submit disabled until a resource id is entered", () => {
    renderPage();
    expect(
      screen.getByRole("button", { name: "Export Bundle" }),
    ).toBeDisabled();
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: "   " },
    });
    expect(
      screen.getByRole("button", { name: "Export Bundle" }),
    ).toBeDisabled();
  });

  it("exports with default redaction and downloads a json file", async () => {
    api.exportTroubleshootingBundle.mockResolvedValue(new Blob(["{}"]));
    renderPage();
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: UUID },
    });
    fireEvent.click(screen.getByRole("button", { name: "Export Bundle" }));
    await waitFor(() =>
      expect(api.exportTroubleshootingBundle).toHaveBeenCalled(),
    );
    const req = api.exportTroubleshootingBundle.mock.calls[0][0];
    expect(req.source_type).toBe("chat_message");
    expect(req.source_id).toBe(UUID);
    expect(req.include_markdown).toBe(false);
    expect(req.redaction.redact_prompts).toBeDefined();
    expect(await screen.findByText(/Bundle exported at/)).toBeInTheDocument();
    expect(clicked[0]).toMatch(/^bundle_chat_message_.*\.json$/);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:x");
  });

  it("sends changed source type, markdown flag and toggled redaction", async () => {
    api.exportTroubleshootingBundle.mockResolvedValue(new Blob(["x"]));
    renderPage();
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "document" },
    });
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: UUID },
    });
    const boxes = screen.getAllByRole("checkbox");
    const prompts = boxes[0] as HTMLInputElement;
    const before = prompts.checked;
    fireEvent.click(prompts);
    fireEvent.click(boxes[boxes.length - 1]);
    fireEvent.click(screen.getByRole("button", { name: "Export Bundle" }));
    await waitFor(() =>
      expect(api.exportTroubleshootingBundle).toHaveBeenCalled(),
    );
    const req = api.exportTroubleshootingBundle.mock.calls[0][0];
    expect(req.source_type).toBe("document");
    expect(req.include_markdown).toBe(true);
    expect(req.redaction.redact_prompts).toBe(!before);
    await waitFor(() => expect(clicked[0]).toMatch(/^bundle_document_.*\.md$/));
  });

  it("shows an error message and no success banner when export fails", async () => {
    api.exportTroubleshootingBundle.mockRejectedValue(new Error("denied"));
    renderPage();
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: UUID },
    });
    fireEvent.click(screen.getByRole("button", { name: "Export Bundle" }));
    await waitFor(() =>
      expect(document.querySelector(".text-red-700")).not.toBeNull(),
    );
    expect(screen.queryByText(/Bundle exported at/)).not.toBeInTheDocument();
    expect(clicked).toHaveLength(0);
  });
});
