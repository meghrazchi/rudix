import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminDeletionStatusPage } from "@/components/admin/AdminDeletionStatusPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  retry: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/documents", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/documents")>()),
  listAdminDocumentDeletion: (o: unknown) => m.list(o),
  retryDeleteDocument: (id: string) => m.retry(id),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function item(over: Record<string, unknown> = {}) {
  return {
    document_id: "d1",
    filename: "contract.pdf",
    file_type: "pdf",
    status: "delete_requested",
    organization_id: "o",
    deletion_requested_at: "2026-06-02T08:00:00Z",
    deletion_hold_reason: null,
    error_message: null,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminDeletionStatusPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [item()], total: 1, limit: 50, offset: 0 });
});

describe("AdminDeletionStatusPage cov2", () => {
  it("renders every status with details, summary counts and retry rules", async () => {
    m.list.mockResolvedValue({
      items: [
        item({ document_id: "a", filename: "a.pdf", status: "deleting" }),
        item({
          document_id: "b",
          filename: "b.pdf",
          status: "failed",
          error_message: "storage down",
          deletion_requested_at: null,
        }),
        item({
          document_id: "c",
          filename: "c.pdf",
          status: "retained_by_policy",
          deletion_hold_reason: "legal hold",
        }),
        item({
          document_id: "d",
          filename: "d.pdf",
          status: "indexed",
          deletion_requested_at: "garbage",
        }),
      ],
      total: 4,
      limit: 50,
      offset: 0,
    });
    renderPage();
    await screen.findByText("a.pdf");
    expect(screen.getByText("storage down")).toBeInTheDocument();
    expect(screen.getByText("legal hold")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1);
    // deleting, failed and (delete_requested none) are retryable; policy-held and indexed are not
    expect(screen.getAllByRole("button", { name: /retry/i })).toHaveLength(2);
  });

  it("retries a deletion and shows the queued feedback", async () => {
    const user = userEvent.setup();
    m.retry.mockResolvedValue({ document_id: "d1", status: "deleting" });
    renderPage();
    await screen.findByText("contract.pdf");
    await user.click(screen.getByRole("button", { name: /retry/i }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("d1");
    expect(m.retry).toHaveBeenCalledWith("d1");
  });

  it("shows retry failures with the trace id", async () => {
    const user = userEvent.setup();
    m.retry.mockRejectedValue(apiError(500, "req-del"));
    renderPage();
    await screen.findByText("contract.pdf");
    await user.click(screen.getByRole("button", { name: /retry/i }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("user-500");
    expect(status).toHaveTextContent("req-del");
  });

  it("toggles failed inclusion and resets paging", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("contract.pdf");
    await user.click(screen.getByRole("checkbox"));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith({
        include_failed: true,
        limit: 50,
        offset: 0,
      }),
    );
  });

  it("paginates in both directions", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      items: [item()],
      total: 120,
      limit: 50,
      offset: 0,
    });
    renderPage();
    await screen.findByText("contract.pdf");
    await user.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 50 }),
      ),
    );
    await user.click(screen.getByRole("button", { name: /previous/i }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 0 }),
      ),
    );
  });

  it("shows forbidden for a denied list and a retryable error otherwise", async () => {
    const user = userEvent.setup();
    m.list.mockRejectedValue(apiError(403, "req-403"));
    const first = renderPage();
    await screen.findByLabelText("Forbidden state");
    expect(screen.getByText(/req-403/)).toBeInTheDocument();
    first.unmount();

    m.list.mockRejectedValueOnce(apiError(500));
    renderPage();
    await screen.findByText("user-500");
    m.list.mockResolvedValue({
      items: [item()],
      total: 1,
      limit: 50,
      offset: 0,
    });
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("contract.pdf");
  });

  it("shows loading, empty and restricted states", async () => {
    m.list.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    expect(screen.getByText(/loading/i)).toBeInTheDocument();
    first.unmount();

    m.list.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    const second = renderPage();
    await waitFor(() => expect(screen.queryByText(/loading/i)).toBeNull());
    second.unmount();

    m.role = "member";
    m.list.mockClear();
    renderPage();
    expect(m.list).not.toHaveBeenCalled();
  });
});
