import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminDeletionStatusPage } from "@/components/admin/AdminDeletionStatusPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  role: "owner",
  list: vi.fn(),
  retry: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: { role: m.role } } }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/documents", () => ({
  listAdminDocumentDeletion: (query: unknown) => m.list(query),
  retryDeleteDocument: (id: string) => m.retry(id),
}));

const item = (over: Record<string, unknown> = {}) => ({
  document_id: "d1",
  filename: "old.pdf",
  file_type: "pdf",
  status: "failed",
  deletion_requested_at: "2026-06-01T00:00:00Z",
  deletion_hold_reason: null,
  error_message: "Storage is down",
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "owner";
  m.list.mockResolvedValue({ items: [item()], total: 1 });
});

it("is for owners and admins", () => {
  m.role = "viewer";
  renderWithProviders(<AdminDeletionStatusPage />);
  expect(screen.getByText("Admin access required")).toBeInTheDocument();
  expect(m.list).not.toHaveBeenCalled();
});

it("shows state and reason; a kept document has no new attempt", async () => {
  m.list.mockResolvedValue({
    items: [
      item(),
      item({
        document_id: "d2",
        filename: "kept.pdf",
        status: "retained_by_policy",
        deletion_hold_reason: "Legal hold",
        error_message: null,
      }),
      item({
        document_id: "d3",
        filename: "wait.pdf",
        status: "delete_requested",
        error_message: null,
        deletion_requested_at: null,
      }),
    ],
    total: 3,
  });
  renderWithProviders(<AdminDeletionStatusPage />);
  const row = (name: string) => within(screen.getByText(name).closest("tr")!);
  await screen.findByText("old.pdf");
  expect(row("old.pdf").getByText("Not fully deleted")).toBeInTheDocument();
  expect(row("old.pdf").getByText("Storage is down")).toBeInTheDocument();
  expect(row("kept.pdf").getByText("Kept by a rule")).toBeInTheDocument();
  expect(row("kept.pdf").getByText("Legal hold")).toBeInTheDocument();
  expect(row("kept.pdf").queryByRole("button")).toBeNull();
  expect(row("wait.pdf").getByText("Waiting")).toBeInTheDocument();
  expect(row("wait.pdf").getAllByText("-")).toHaveLength(2);
  press("Columns");
  for (const name of ["Type", "Document ID"]) {
    fireEvent.click(screen.getByRole("checkbox", { name }));
  }
  expect(row("old.pdf").getByText("d1")).toBeInTheDocument();
});

it("starts a deletion again and shows a failure with its ID", async () => {
  m.retry.mockRejectedValueOnce(apiError(500, "Not started", "req-9"));
  m.retry.mockRejectedValueOnce(apiError(500, "Again not"));
  renderWithProviders(<AdminDeletionStatusPage />);
  await screen.findByText("old.pdf");
  press("Try again");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Not started (Request ID: req-9)",
  );
  press("Dismiss");
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  press("Try again");
  expect(await screen.findByRole("alert")).toHaveTextContent(/^Again not$/);
  press("Try again");
  expect(await screen.findByRole("status")).toHaveTextContent(
    "The deletion of old.pdf starts again.",
  );
  expect(m.retry).toHaveBeenLastCalledWith("d1");
  await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
  press("Dismiss");
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
});

it("pages, and adds failed deletions from the first page", async () => {
  m.list.mockImplementation(async (query: { offset: number }) => ({
    items: [item({ filename: `From ${query.offset}` })],
    total: 60,
  }));
  renderWithProviders(<AdminDeletionStatusPage />);
  await screen.findByText("From 0");
  press("Next page");
  await screen.findByText("From 50");
  fireEvent.click(screen.getByRole("checkbox", { name: /Also show/ }));
  await waitFor(() =>
    expect(m.list).toHaveBeenLastCalledWith({
      include_failed: true,
      limit: 50,
      offset: 0,
    }),
  );
  fireEvent.click(screen.getByRole("checkbox", { name: /Also show/ }));
  await waitFor(() =>
    expect(m.list).toHaveBeenLastCalledWith({
      include_failed: false,
      limit: 50,
      offset: 0,
    }),
  );
});

it("shows forbidden, an error with retry, and the empty list", async () => {
  m.list.mockRejectedValueOnce(apiError(403));
  const { unmount } = renderWithProviders(<AdminDeletionStatusPage />);
  expect(await screen.findByText("You do not have access")).toBeInTheDocument();
  unmount();
  m.list.mockRejectedValueOnce(apiError(500, "List is down"));
  m.list.mockResolvedValueOnce({ items: [], total: 0 });
  renderWithProviders(<AdminDeletionStatusPage />);
  await screen.findByText("List is down");
  press("Retry");
  expect(await screen.findByText("No deletions in progress")).toBeVisible();
});
