import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdminDeletionStatusPage } from "@/components/admin/AdminDeletionStatusPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  listAdminDocumentDeletion: vi.fn(async () => ({
    items: [
      {
        document_id: "d1",
        filename: "contract.pdf",
        file_type: "pdf",
        status: "delete_requested",
        organization_id: "o",
        deletion_requested_at: "2026-06-02T08:00:00Z",
        deletion_hold_reason: null,
        error_message: null,
      },
    ],
    total: 1,
    limit: 50,
    offset: 0,
  })),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AdminDeletionStatusPage date formatting", () => {
  it("shows the stored value when the locale formatter fails", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("unsupported locale");
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminDeletionStatusPage />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("2026-06-02T08:00:00Z")).toBeInTheDocument();
  });
});
