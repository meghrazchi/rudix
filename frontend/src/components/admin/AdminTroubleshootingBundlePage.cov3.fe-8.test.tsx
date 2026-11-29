import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTroubleshootingBundlePage } from "@/components/admin/AdminTroubleshootingBundlePage";

const api = vi.hoisted(() => ({ exportTroubleshootingBundle: vi.fn() }));

vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    hasPermission: () => true,
    isLoading: false,
  }),
}));

vi.mock("@/lib/api/troubleshooting-bundle", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/lib/api/troubleshooting-bundle")
  >()),
  exportTroubleshootingBundle: api.exportTroubleshootingBundle,
}));

const UUID = "123e4567-e89b-12d3-a456-426614174000";
const originalCreate = URL.createObjectURL;
const originalRevoke = URL.revokeObjectURL;

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminTroubleshootingBundlePage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
  URL.createObjectURL = originalCreate;
  URL.revokeObjectURL = originalRevoke;
});

describe("AdminTroubleshootingBundlePage redaction and guards", () => {
  it("does not export when the form is submitted without an id", () => {
    const { container } = renderPage();
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: "   " },
    });
    fireEvent.submit(container.querySelector("form")!);
    expect(api.exportTroubleshootingBundle).not.toHaveBeenCalled();
  });

  it("sends each redaction rule that was switched off", async () => {
    api.exportTroubleshootingBundle.mockResolvedValue(new Blob(["{}"]));
    const { container } = renderPage();
    fireEvent.change(screen.getByPlaceholderText(/123e4567/), {
      target: { value: UUID },
    });
    for (const name of [
      /^Redact source snippets/,
      /^Redact PII/,
      /^Redact source content/,
      /^Include redacted logs/,
    ]) {
      const toggle = screen.getByRole("checkbox", { name });
      expect(toggle).toBeChecked();
      fireEvent.click(toggle);
      expect(toggle).not.toBeChecked();
    }
    fireEvent.submit(container.querySelector("form")!);
    await waitFor(() =>
      expect(api.exportTroubleshootingBundle).toHaveBeenCalled(),
    );
    expect(api.exportTroubleshootingBundle.mock.calls[0][0].redaction).toEqual({
      redact_prompts: true,
      redact_snippets: false,
      redact_pii: false,
      redact_source_content: false,
      include_redacted_logs: false,
    });
  });
});
